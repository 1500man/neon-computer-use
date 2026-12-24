"""Persistent Windows UI Automation worker backed by built-in .NET UIAutomationClient.

Starts one lightweight Windows PowerShell process lazily and communicates over
UTF-8 newline-delimited JSON so repeated UI inspections take ~40-100ms with
zero external pip dependencies.
"""

from __future__ import annotations

import json
import subprocess
import threading
from dataclasses import dataclass
from typing import Any, Optional

from win32_input import Rect, normalize_point

_POWERSHELL_WORKER = r"""
[Console]::InputEncoding  = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$interactiveTypes = @{
    'ControlType.Button'      = 'Button'
    'ControlType.Edit'        = 'Edit'
    'ControlType.Document'    = 'Document'
    'ControlType.ComboBox'    = 'ComboBox'
    'ControlType.ListItem'    = 'ListItem'
    'ControlType.MenuItem'    = 'MenuItem'
    'ControlType.TabItem'     = 'TabItem'
    'ControlType.CheckBox'    = 'CheckBox'
    'ControlType.RadioButton' = 'RadioButton'
    'ControlType.Hyperlink'   = 'Hyperlink'
    'ControlType.TreeItem'    = 'TreeItem'
    'ControlType.DataItem'    = 'DataItem'
    'ControlType.Slider'      = 'Slider'
    'ControlType.SplitButton' = 'SplitButton'
    'ControlType.MenuBar'     = 'MenuBar'
    'ControlType.ToolBar'     = 'ToolBar'
}

function Inspect-Window {
    param(
        [Int64]$Hwnd,
        [int]$MaxElements,
        [int]$MaxDepth,
        [string]$FilterText,
        [int]$TimeoutMs
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $root = $null
    if ($Hwnd -gt 0) {
        $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Hwnd)
    } else {
        $root = [System.Windows.Automation.AutomationElement]::FocusedElement
    }
    if ($null -eq $root) {
        return @{ ok = $false; error = 'Could not resolve target AutomationElement'; elements = @() }
    }

    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $queue = New-Object System.Collections.Generic.Queue[object]
    $queue.Enqueue(@($root, 0))
    $results = New-Object System.Collections.Generic.List[object]
    $visited = 0
    $filterLower = if ($FilterText) { $FilterText.ToLowerInvariant() } else { '' }
    $focusedSummary = $null

    try {
        $fe = [System.Windows.Automation.AutomationElement]::FocusedElement
        if ($null -ne $fe) {
            $fc = $fe.Current
            $focusedSummary = @{
                role = ($fc.ControlType.ProgrammaticName -replace '^ControlType\.', '')
                name = if ($fc.Name) { $fc.Name.Substring(0, [Math]::Min(80, $fc.Name.Length)) } else { '' }
                is_password = [bool]$fc.IsPassword
            }
        }
    } catch {}

    while ($queue.Count -gt 0 -and $results.Count -lt $MaxElements -and $visited -lt 900) {
        if ($sw.ElapsedMilliseconds -gt $TimeoutMs) { break }
        $pair = $queue.Dequeue()
        $el = $pair[0]
        $depth = [int]$pair[1]
        $visited++

        try {
            $cur = $el.Current
            if ($cur.IsOffscreen) { continue }
            $prog = $cur.ControlType.ProgrammaticName
            $role = $interactiveTypes[$prog]
            $rect = $cur.BoundingRectangle

            if ($null -ne $role -and -not $rect.IsEmpty -and $rect.Width -ge 4 -and $rect.Height -ge 4 -and `
                -not [double]::IsInfinity($rect.Left) -and -not [double]::IsInfinity($rect.Top)) {
                $name = if ($cur.Name) { ($cur.Name -replace '[\r\n\t]+', ' ').Trim() } else { '' }
                if ($name.Length -gt 80) { $name = $name.Substring(0, 80) }

                $aid = if ($cur.AutomationId) { $cur.AutomationId } else { '' }
                $isPwd = [bool]$cur.IsPassword
                $val = ''
                if ($isPwd) {
                    $val = '***'
                } elseif ($role -eq 'Edit' -or $role -eq 'ComboBox' -or $role -eq 'Document') {
                    try {
                        $vp = $null
                        if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                            $rawVal = $vp.Current.Value
                            if ($rawVal) {
                                $rawVal = ($rawVal -replace '[\r\n\t]+', ' ').Trim()
                                $val = if ($rawVal.Length -gt 60) { $rawVal.Substring(0, 60) + '...' } else { $rawVal }
                            }
                        }
                    } catch {}
                }

                $matches = $true
                if ($filterLower.Length -gt 0) {
                    $hay = ($name + ' ' + $aid + ' ' + $role + ' ' + $val).ToLowerInvariant()
                    $matches = $hay.Contains($filterLower)
                }

                if ($matches -and ($name.Length -gt 0 -or $role -eq 'Edit' -or $role -eq 'ComboBox' -or $aid.Length -gt 0)) {
                    $results.Add(@{
                        role        = $role
                        name        = $name
                        aid         = $aid
                        value       = $val
                        enabled     = [bool]$cur.IsEnabled
                        focused     = [bool]$cur.HasKeyboardFocus
                        is_password = $isPwd
                        rect        = @([int][Math]::Round($rect.Left), [int][Math]::Round($rect.Top), [int][Math]::Round($rect.Right), [int][Math]::Round($rect.Bottom))
                    })
                }
            }

            if ($depth -lt $MaxDepth) {
                $child = $walker.GetFirstChild($el)
                $childCount = 0
                while ($null -ne $child -and $childCount -lt 80) {
                    $queue.Enqueue(@($child, $depth + 1))
                    $child = $walker.GetNextSibling($child)
                    $childCount++
                }
            }
        } catch {}
    }

    return @{
        ok       = $true
        elapsed_ms = [int]$sw.ElapsedMilliseconds
        visited  = $visited
        focused  = $focusedSummary
        elements = $results
    }
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $line = $line.Trim()
    if ($line.Length -eq 0) { continue }
    try {
        $req = $line | ConvertFrom-Json
        if ($req.op -eq 'ping') {
            $resp = @{ ok = $true; pong = $true }
        } elseif ($req.op -eq 'inspect') {
            $resp = Inspect-Window `
                -Hwnd ([Int64]$req.hwnd) `
                -MaxElements ([int]$req.max_elements) `
                -MaxDepth ([int]$req.max_depth) `
                -FilterText ([string]$req.filter_text) `
                -TimeoutMs ([int]$req.timeout_ms)
        } else {
            $resp = @{ ok = $false; error = "Unknown op: $($req.op)" }
        }
    } catch {
        $resp = @{ ok = $false; error = $_.Exception.Message }
    }
    [Console]::Out.WriteLine(($resp | ConvertTo-Json -Compress -Depth 6))
    [Console]::Out.Flush()
}
"""


@dataclass(frozen=True)
class UIElement:
    id: int
    role: str
    name: str
    automation_id: str
    value: str
    enabled: bool
    focused: bool
    is_password: bool
    rect: Rect
    norm_x: int
    norm_y: int

    def to_compact_line(self) -> str:
        """Ultra-low-token single-line representation for Neon."""
        flags = []
        if self.focused:
            flags.append("*")
        if not self.enabled:
            flags.append("disabled")
        if self.is_password:
            flags.append("password")
        flag_str = f" [{' '.join(flags)}]" if flags else ""
        label = self.name or self.automation_id or "(unnamed)"
        val_str = f' val="{self.value}"' if self.value else ""
        return f'#{self.id} [{self.role}] "{label}"{val_str} ({self.norm_x},{self.norm_y}){flag_str}'

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "name": self.name,
            "automation_id": self.automation_id,
            "value": self.value,
            "enabled": self.enabled,
            "focused": self.focused,
            "is_password": self.is_password,
            "center_norm": [self.norm_x, self.norm_y],
            "rect": self.rect.to_dict(),
        }


class UIABridge:
    """Thread-safe wrapper around the persistent Windows UIA PowerShell worker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _POWERSHELL_WORKER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        return self._proc

    def close(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=2)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
            self._proc = None

    def _rpc(self, payload: dict[str, Any], timeout_s: float = 6.0) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_started()
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except Exception:
                self.close()
                proc = self._ensure_started()
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()

            result_holder: list[Optional[str]] = [None]

            def _reader() -> None:
                assert proc.stdout is not None
                result_holder[0] = proc.stdout.readline()

            t = threading.Thread(target=_reader, daemon=True)
            t.start()
            t.join(timeout=timeout_s)
            if t.is_alive() or not result_holder[0]:
                self.close()
                return {"ok": False, "error": "UIA worker timed out or returned EOF", "elements": []}
            try:
                return json.loads(result_holder[0])
            except json.JSONDecodeError as exc:
                return {"ok": False, "error": f"Invalid UIA JSON: {exc}", "elements": []}

    def inspect(
        self,
        hwnd: int,
        scope_rect: Rect,
        max_elements: int = 80,
        max_depth: int = 9,
        filter_text: str = "",
        timeout_ms: int = 2500,
    ) -> tuple[list[UIElement], Optional[dict[str, Any]], dict[str, Any]]:
        raw = self._rpc(
            {
                "op": "inspect",
                "hwnd": int(hwnd),
                "max_elements": max(1, min(150, int(max_elements))),
                "max_depth": max(1, min(14, int(max_depth))),
                "filter_text": filter_text or "",
                "timeout_ms": max(300, min(5000, int(timeout_ms))),
            },
            timeout_s=(timeout_ms / 1000.0) + 4.0,
        )

        elements: list[UIElement] = []
        seen_centers: set[tuple[int, int, str]] = set()
        for item in raw.get("elements") or []:
            r = item.get("rect") or [0, 0, 0, 0]
            if len(r) != 4:
                continue
            el_rect = Rect(int(r[0]), int(r[1]), int(r[2]), int(r[3]))
            cx = (el_rect.left + el_rect.right) // 2
            cy = (el_rect.top + el_rect.bottom) // 2
            # Skip elements completely outside the active scope rect
            if cx < scope_rect.left - 2 or cx > scope_rect.right + 2 or cy < scope_rect.top - 2 or cy > scope_rect.bottom + 2:
                continue
            nx, ny = normalize_point(cx, cy, scope_rect)
            # Deduplicate elements with almost identical centers and names
            dedup_key = (nx // 5, ny // 5, (item.get("name") or "").lower())
            if dedup_key in seen_centers:
                continue
            seen_centers.add(dedup_key)
            elements.append(
                UIElement(
                    id=len(elements) + 1,
                    role=str(item.get("role") or "Control"),
                    name=str(item.get("name") or ""),
                    automation_id=str(item.get("aid") or ""),
                    value=str(item.get("value") or ""),
                    enabled=bool(item.get("enabled", True)),
                    focused=bool(item.get("focused", False)),
                    is_password=bool(item.get("is_password", False)),
                    rect=el_rect,
                    norm_x=nx,
                    norm_y=ny,
                )
            )

        meta = {
            "uia_ok": bool(raw.get("ok")),
            "elapsed_ms": raw.get("elapsed_ms", 0),
            "visited": raw.get("visited", 0),
            "error": raw.get("error"),
        }
        return elements, raw.get("focused"), meta
