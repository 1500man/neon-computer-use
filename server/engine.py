"""Unified Neon-optimized Computer Use engine.

Combines:
- 0-1000 Gemini-native normalized coordinates (DPI-aware, window-scoped or desktop-scoped)
- Zero-image-token Windows UI Automation inspection (`inspect_ui`)
- Adaptive screen capture + Set-of-Mark + 0-1000 grid + region zoom + diff skipping
- Multi-step action batching (`execute_batch`) to minimize Neon turns and tokens
- Official Computer Use aligned `intent` logging and HITL safety confirmation gates
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from capture import CaptureResult, ScreenCapturer
from safety import SafetyGuard, SafetyVerdict
from uia_bridge import UIABridge, UIElement
from win32_input import (
    FailsafeTriggeredError,
    Rect,
    WindowInfo,
    activate_window,
    click_pixel,
    denormalize_point,
    drag_pixel,
    enable_dpi_awareness,
    get_foreground_window_info,
    get_primary_screen_rect,
    get_window_process_name,
    get_window_rect,
    get_window_title,
    is_point_owned_by_window,
    is_window_foreground,
    list_visible_windows,
    scroll_pixel,
    send_key_combination,
    send_unicode_text,
)


@dataclass
class ActiveScope:
    mode: str = "window"  # "window" | "desktop"
    hwnd: Optional[int] = None
    title: str = ""
    process: str = ""
    rect: Rect = field(default_factory=get_primary_screen_rect)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "hwnd": self.hwnd,
            "title": self.title,
            "process": self.process,
            "rect": self.rect.to_dict(),
        }


class NeonComputerUseEngine:
    """Stateful execution engine backing the Neon Computer Use MCP tools."""

    def __init__(
        self,
        uia: Optional[UIABridge] = None,
        capturer: Optional[ScreenCapturer] = None,
        safety: Optional[SafetyGuard] = None,
        enable_failsafe: bool = True,
    ) -> None:
        self.dpi_mode = enable_dpi_awareness()
        self.uia = uia or UIABridge()
        self.capturer = capturer or ScreenCapturer()
        self.safety = safety or SafetyGuard()
        self.enable_failsafe = enable_failsafe
        self._bound_hwnd: Optional[int] = None
        self._scope_mode: str = "window"
        self._elements: dict[int, UIElement] = {}
        self._last_elements_list: list[UIElement] = []

    def close(self) -> None:
        self.uia.close()

    def resolve_scope(self) -> ActiveScope:
        if self._scope_mode == "desktop":
            fg = get_foreground_window_info()
            return ActiveScope(
                mode="desktop",
                hwnd=fg.hwnd if fg else None,
                title=fg.title if fg else "Desktop",
                process=fg.process_name if fg else "",
                rect=get_primary_screen_rect(),
            )

        if self._bound_hwnd:
            rect = get_window_rect(self._bound_hwnd)
            if rect is not None:
                return ActiveScope(
                    mode="window",
                    hwnd=self._bound_hwnd,
                    title=get_window_title(self._bound_hwnd),
                    process=get_window_process_name(self._bound_hwnd),
                    rect=rect,
                )
            self._bound_hwnd = None

        fg = get_foreground_window_info()
        if fg is not None:
            return ActiveScope(
                mode="window",
                hwnd=fg.hwnd,
                title=fg.title,
                process=fg.process_name,
                rect=fg.rect,
            )
        return ActiveScope(mode="desktop", hwnd=None, title="Desktop", process="", rect=get_primary_screen_rect())

    def _cache_elements(self, elements: list[UIElement]) -> None:
        self._last_elements_list = elements
        self._elements = {el.id: el for el in elements}

    def _resolve_target(
        self,
        scope: ActiveScope,
        element_id: Optional[int] = None,
        x: Optional[float] = None,
        y: Optional[float] = None,
    ) -> tuple[int, int, str, bool]:
        """Resolve either cached element_id or 0-1000 (x, y) to physical pixel coords + label."""
        if element_id is not None:
            el = self._elements.get(int(element_id))
            if el is None:
                raise ValueError(
                    f"Element #{element_id} not found in cache. Call inspect_ui or capture_screen(annotate=true) first."
                )
            px = (el.rect.left + el.rect.right) // 2
            py = (el.rect.top + el.rect.bottom) // 2
            label = f"#{el.id} [{el.role}] {el.name or el.automation_id}"
            return px, py, label, el.is_password
        if x is not None and y is not None:
            px, py = denormalize_point(x, y, scope.rect)
            return px, py, f"({int(round(x))},{int(round(y))})", False
        raise ValueError("Provide either element_id or both x and y (0-1000 normalized).")

    def _ensure_bound_window_ready(
        self,
        scope: ActiveScope,
        px: Optional[int] = None,
        py: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        """Ensure the bound target window is actually foreground and unoccluded before input.

        Prevents accidental clicks on overlapping apps or lost focus after permission dialogs.
        """
        if scope.mode != "window" or not scope.hwnd:
            return None

        if not is_window_foreground(scope.hwnd):
            activate_window(scope.hwnd)
            time.sleep(0.1)

        if px is not None and py is not None and not is_point_owned_by_window(px, py, scope.hwnd):
            activate_window(scope.hwnd)
            time.sleep(0.12)
            if not is_point_owned_by_window(px, py, scope.hwnd):
                return {
                    "ok": False,
                    "occluded": True,
                    "error": (
                        f"Target point ({px}, {py}) is occluded by another window above '{scope.title}'. "
                        "Refusing to click the wrong window. Move/minimize overlapping windows or re-focus."
                    ),
                }
        return None
    def _safety_block_response(self, verdict: SafetyVerdict) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        return (
            {
                "ok": False,
                "requires_confirmation": True,
                "risk_category": verdict.risk_category,
                "reason": verdict.reason,
                "confirm_token": verdict.confirm_token,
                "instruction": (
                    "STOP and ask the user for explicit approval before re-calling with this confirm_token."
                ),
            },
            None,
        )

    def _build_post_action_observation(
        self,
        scope: ActiveScope,
        return_mode: str,
        settle_ms: int,
        quality: str = "medium",
    ) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        if settle_ms > 0:
            time.sleep(min(5.0, settle_ms / 1000.0))

        fresh_scope = self.resolve_scope()
        mode = (return_mode or "summary").lower()

        if mode == "none":
            return {"scope": fresh_scope.to_dict()}, None

        if mode == "summary":
            changed, diff_score = self.capturer.compute_screen_changed(fresh_scope.rect)
            return {
                "scope": fresh_scope.to_dict(),
                "screen_changed": changed,
                "diff_score": diff_score,
            }, None

        if mode == "ui_tree":
            elements, focused, uia_meta = self.uia.inspect(
                hwnd=fresh_scope.hwnd or 0,
                scope_rect=fresh_scope.rect,
                max_elements=80,
            )
            self._cache_elements(elements)
            changed, diff_score = self.capturer.compute_screen_changed(fresh_scope.rect)
            return {
                "scope": fresh_scope.to_dict(),
                "screen_changed": changed,
                "diff_score": diff_score,
                "focused": focused,
                "element_count": len(elements),
                "elements_compact": "\n".join(el.to_compact_line() for el in elements),
                "uia_meta": uia_meta,
            }, None

        if mode in ("screenshot", "som"):
            elements: list[UIElement] = []
            focused = None
            if mode == "som":
                elements, focused, _ = self.uia.inspect(
                    hwnd=fresh_scope.hwnd or 0,
                    scope_rect=fresh_scope.rect,
                    max_elements=80,
                )
                self._cache_elements(elements)
            cap = self.capturer.capture(
                scope_rect=fresh_scope.rect,
                quality=quality,
                annotate_elements=elements if mode == "som" else None,
            )
            obs: dict[str, Any] = {
                "scope": fresh_scope.to_dict(),
                "screen_changed": cap.screen_changed,
                "diff_score": cap.diff_score,
                "image_size": [cap.width, cap.height],
                "image_bytes": cap.bytes_size,
                "saved_path": cap.saved_path,
            }
            if mode == "som":
                obs["focused"] = focused
                obs["element_count"] = len(elements)
                obs["elements_compact"] = "\n".join(el.to_compact_line() for el in elements)
            return obs, cap

        return {"scope": fresh_scope.to_dict()}, None

    # ---- Tool implementations ----

    def list_windows(self, limit: int = 25) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        wins = list_visible_windows(limit=max(1, min(60, int(limit))))
        lines = [
            f"{'*' if w.is_active else ' '} hwnd={w.hwnd} [{w.process_name}] \"{w.title}\" ({w.rect.width}x{w.rect.height})"
            for w in wins
        ]
        return (
            {
                "ok": True,
                "dpi_mode": self.dpi_mode,
                "count": len(wins),
                "windows_compact": "\n".join(lines),
                "windows": [w.to_dict() for w in wins],
            },
            None,
        )

    def focus_window(
        self,
        title_contains: Optional[str] = None,
        hwnd: Optional[int] = None,
        mode: str = "window",
    ) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        if mode.lower() == "desktop":
            self._scope_mode = "desktop"
            self._bound_hwnd = None
            self._elements.clear()
            scope = self.resolve_scope()
            return {"ok": True, "scope": scope.to_dict(), "message": "Switched to primary desktop scope (0-1000)."}, None

        target_hwnd: Optional[int] = int(hwnd) if hwnd else None
        matched_window: Optional[WindowInfo] = None
        if target_hwnd is None and title_contains:
            needle = title_contains.lower()
            for w in list_visible_windows(limit=60):
                if needle in w.title.lower() or needle in w.process_name.lower():
                    target_hwnd = w.hwnd
                    matched_window = w
                    break

        if not target_hwnd:
            return {
                "ok": False,
                "error": f"No matching window found for title_contains={title_contains!r}, hwnd={hwnd!r}. Call list_windows first.",
            }, None

        activated = activate_window(target_hwnd)
        time.sleep(0.15)
        self._scope_mode = "window"
        self._bound_hwnd = target_hwnd
        self._elements.clear()
        scope = self.resolve_scope()
        is_fg = is_window_foreground(target_hwnd)
        return {
            "ok": bool(activated or is_fg),
            "is_foreground": is_fg,
            "scope": scope.to_dict(),
            "matched": matched_window.title if matched_window else scope.title,
        }, None

    def inspect_ui(
        self,
        filter_text: str = "",
        max_elements: int = 80,
        max_depth: int = 9,
    ) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        scope = self.resolve_scope()
        elements, focused, uia_meta = self.uia.inspect(
            hwnd=scope.hwnd or 0,
            scope_rect=scope.rect,
            max_elements=max_elements,
            max_depth=max_depth,
            filter_text=filter_text,
        )
        self._cache_elements(elements)
        return (
            {
                "ok": True,
                "scope": scope.to_dict(),
                "focused": focused,
                "element_count": len(elements),
                "elements_compact": "\n".join(el.to_compact_line() for el in elements),
                "uia_meta": uia_meta,
                "hint": "Zero image tokens used. Click via click(element_id=N) or type_text(element_id=N, ...). Use capture_screen only if visual layout is needed.",
            },
            None,
        )

    def capture_screen(
        self,
        quality: str = "medium",
        annotate: bool = True,
        grid: bool = False,
        region: Optional[list[int]] = None,
        skip_if_unchanged: bool = False,
        max_elements: int = 60,
    ) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        scope = self.resolve_scope()
        elements: list[UIElement] = []
        focused = None
        if annotate:
            elements, focused, _ = self.uia.inspect(
                hwnd=scope.hwnd or 0,
                scope_rect=scope.rect,
                max_elements=max_elements,
            )
            self._cache_elements(elements)

        cap = self.capturer.capture(
            scope_rect=scope.rect,
            quality=quality,
            annotate_elements=elements if annotate else None,
            draw_grid=grid,
            region_norm=region,
            skip_if_unchanged=skip_if_unchanged,
        )
        data: dict[str, Any] = {
            "ok": True,
            "scope": scope.to_dict(),
            "coordinate_system": "0-1000 normalized to active scope rect",
            "quality": quality,
            "screen_changed": cap.screen_changed,
            "diff_score": cap.diff_score,
            "skipped_image": cap.skipped_image,
            "image_size": [cap.width, cap.height],
            "image_bytes": cap.bytes_size,
            "saved_path": cap.saved_path,
            "crop_region_norm": cap.crop_region_norm,
        }
        if annotate:
            data["focused"] = focused
            data["element_count"] = len(elements)
            data["elements_compact"] = "\n".join(el.to_compact_line() for el in elements)
        return data, cap

    def click(
        self,
        intent: str,
        element_id: Optional[int] = None,
        x: Optional[float] = None,
        y: Optional[float] = None,
        button: str = "left",
        clicks: int = 1,
        hover_only: bool = False,
        return_mode: str = "summary",
        settle_ms: int = 250,
        quality: str = "medium",
        confirm_token: Optional[str] = None,
        allow_self: bool = False,
    ) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        scope = self.resolve_scope()
        px, py, label, is_pwd = self._resolve_target(scope, element_id=element_id, x=x, y=y)
        verdict = self.safety.evaluate(
            action="click",
            intent=intent,
            target_label=label,
            window_title=scope.title,
            process_name=scope.process,
            is_password_field=is_pwd and not hover_only,
            allow_self=allow_self,
            confirm_token=confirm_token,
        )
        if not verdict.allowed:
            return self._safety_block_response(verdict)

        focus_err = self._ensure_bound_window_ready(scope, px=px, py=py)
        if focus_err is not None:
            return focus_err, None

        try:
            click_pixel(
                px,
                py,
                button=button,
                clicks=int(clicks),
                hover_only=bool(hover_only),
                failsafe=self.enable_failsafe,
            )
            self.safety.record_action("click", intent, {"target": label, "px": [px, py], "button": button}, ok=True)
        except FailsafeTriggeredError as exc:
            self.safety.record_action("click", intent, {"error": str(exc)}, ok=False)
            return {"ok": False, "failsafe_triggered": True, "error": str(exc)}, None

        obs, cap = self._build_post_action_observation(scope, return_mode=return_mode, settle_ms=settle_ms, quality=quality)
        return {"ok": True, "action": "hover" if hover_only else "click", "target": label, "pixel": [px, py], **obs}, cap

    def type_text(
        self,
        text: str,
        intent: str,
        element_id: Optional[int] = None,
        x: Optional[float] = None,
        y: Optional[float] = None,
        clear_first: bool = False,
        press_enter: bool = False,
        method: str = "auto",
        return_mode: str = "summary",
        settle_ms: int = 250,
        quality: str = "medium",
        confirm_token: Optional[str] = None,
        allow_self: bool = False,
    ) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        scope = self.resolve_scope()
        label = "focused_control"
        is_pwd = False
        click_coords: Optional[tuple[int, int]] = None
        if element_id is not None or (x is not None and y is not None):
            px, py, label, is_pwd = self._resolve_target(scope, element_id=element_id, x=x, y=y)
            click_coords = (px, py)

        verdict = self.safety.evaluate(
            action="type_text",
            intent=intent,
            target_label=label,
            window_title=scope.title,
            process_name=scope.process,
            is_password_field=is_pwd,
            allow_self=allow_self,
            confirm_token=confirm_token,
        )
        if not verdict.allowed:
            return self._safety_block_response(verdict)

        focus_err = self._ensure_bound_window_ready(
            scope,
            px=click_coords[0] if click_coords else None,
            py=click_coords[1] if click_coords else None,
        )
        if focus_err is not None:
            return focus_err, None

        try:
            if click_coords is not None:
                click_pixel(click_coords[0], click_coords[1], failsafe=self.enable_failsafe)
                time.sleep(0.06)
            if clear_first:
                send_key_combination("Ctrl+A", failsafe=self.enable_failsafe)
                time.sleep(0.03)
                send_key_combination("Backspace", failsafe=self.enable_failsafe)
                time.sleep(0.03)
            used_method = send_unicode_text(text, method=method, failsafe=self.enable_failsafe)
            if press_enter:
                time.sleep(0.04)
                send_key_combination("Enter", failsafe=self.enable_failsafe)
            self.safety.record_action(
                "type_text",
                intent,
                {"target": label, "chars": len(text), "method": used_method, "press_enter": press_enter},
                ok=True,
            )
        except FailsafeTriggeredError as exc:
            self.safety.record_action("type_text", intent, {"error": str(exc)}, ok=False)
            return {"ok": False, "failsafe_triggered": True, "error": str(exc)}, None

        obs, cap = self._build_post_action_observation(scope, return_mode=return_mode, settle_ms=settle_ms, quality=quality)
        return {
            "ok": True,
            "action": "type_text",
            "target": label,
            "chars": len(text),
            "method": used_method,
            **obs,
        }, cap

    def keyboard_and_scroll(
        self,
        action: str,
        intent: str,
        keys: Optional[str] = None,
        direction: str = "down",
        amount: int = 3,
        element_id: Optional[int] = None,
        x: Optional[float] = None,
        y: Optional[float] = None,
        dest_x: Optional[float] = None,
        dest_y: Optional[float] = None,
        wait_ms: int = 500,
        return_mode: str = "summary",
        settle_ms: int = 250,
        quality: str = "medium",
        confirm_token: Optional[str] = None,
        allow_self: bool = False,
    ) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        scope = self.resolve_scope()
        act = action.lower()

        verdict = self.safety.evaluate(
            action=act,
            intent=intent,
            target_label=keys or act,
            window_title=scope.title,
            process_name=scope.process,
            key_combo=keys or "" if act == "key_combination" else "",
            allow_self=allow_self or (act == "wait"),
            confirm_token=confirm_token,
        )
        if not verdict.allowed:
            return self._safety_block_response(verdict)

        if act != "wait":
            focus_err = self._ensure_bound_window_ready(scope)
            if focus_err is not None:
                return focus_err, None

        try:
            if act == "key_combination":
                if not keys:
                    raise ValueError("keys is required when action='key_combination'")
                send_key_combination(keys, failsafe=self.enable_failsafe)
            elif act == "scroll":
                px = py = None
                if element_id is not None or (x is not None and y is not None):
                    px, py, _, _ = self._resolve_target(scope, element_id=element_id, x=x, y=y)
                scroll_pixel(px, py, direction=direction, amount=int(amount), failsafe=self.enable_failsafe)
            elif act == "drag_and_drop":
                if x is None or y is None or dest_x is None or dest_y is None:
                    raise ValueError("x, y, dest_x, dest_y (0-1000) are required for drag_and_drop")
                sx, sy = denormalize_point(x, y, scope.rect)
                ex, ey = denormalize_point(dest_x, dest_y, scope.rect)
                drag_pixel(sx, sy, ex, ey, failsafe=self.enable_failsafe)
            elif act == "wait":
                time.sleep(max(0.05, min(10.0, int(wait_ms) / 1000.0)))
                settle_ms = 0
            else:
                raise ValueError(f"Unsupported action: {action}. Use key_combination | scroll | drag_and_drop | wait.")

            self.safety.record_action(act, intent, {"keys": keys, "direction": direction, "amount": amount}, ok=True)
        except FailsafeTriggeredError as exc:
            self.safety.record_action(act, intent, {"error": str(exc)}, ok=False)
            return {"ok": False, "failsafe_triggered": True, "error": str(exc)}, None

        obs, cap = self._build_post_action_observation(scope, return_mode=return_mode, settle_ms=settle_ms, quality=quality)
        return {"ok": True, "action": act, **obs}, cap

    def execute_batch(
        self,
        steps: list[dict[str, Any]],
        intent: str,
        return_mode: str = "ui_tree",
        settle_ms: int = 350,
        quality: str = "medium",
        confirm_token: Optional[str] = None,
        allow_self: bool = False,
    ) -> tuple[dict[str, Any], Optional[CaptureResult]]:
        """Execute up to 10 deterministic steps in a single Neon turn with one final observation."""
        if not steps:
            return {"ok": False, "error": "steps must be a non-empty list"}, None
        if len(steps) > 10:
            return {"ok": False, "error": "execute_batch supports at most 10 steps per call"}, None

        executed: list[dict[str, Any]] = []
        for idx, step in enumerate(steps):
            st_action = str(step.get("action") or "").lower()
            st_intent = str(step.get("intent") or f"{intent} [step {idx + 1}]")
            # Consume confirm_token only on the first step that needs it, or explicit step token
            st_token = step.get("confirm_token") or (confirm_token if idx == 0 else None)

            if st_action == "click":
                res, _ = self.click(
                    intent=st_intent,
                    element_id=step.get("element_id"),
                    x=step.get("x"),
                    y=step.get("y"),
                    button=str(step.get("button", "left")),
                    clicks=int(step.get("clicks", 1)),
                    hover_only=bool(step.get("hover_only", False)),
                    return_mode="none",
                    settle_ms=int(step.get("delay_ms", 120)),
                    confirm_token=st_token,
                    allow_self=allow_self,
                )
            elif st_action == "type_text":
                res, _ = self.type_text(
                    text=str(step.get("text", "")),
                    intent=st_intent,
                    element_id=step.get("element_id"),
                    x=step.get("x"),
                    y=step.get("y"),
                    clear_first=bool(step.get("clear_first", False)),
                    press_enter=bool(step.get("press_enter", False)),
                    method=str(step.get("method", "auto")),
                    return_mode="none",
                    settle_ms=int(step.get("delay_ms", 120)),
                    confirm_token=st_token,
                    allow_self=allow_self,
                )
            elif st_action in ("key_combination", "scroll", "drag_and_drop", "wait"):
                res, _ = self.keyboard_and_scroll(
                    action=st_action,
                    intent=st_intent,
                    keys=step.get("keys"),
                    direction=str(step.get("direction", "down")),
                    amount=int(step.get("amount", 3)),
                    element_id=step.get("element_id"),
                    x=step.get("x"),
                    y=step.get("y"),
                    dest_x=step.get("dest_x"),
                    dest_y=step.get("dest_y"),
                    wait_ms=int(step.get("wait_ms", 300)),
                    return_mode="none",
                    settle_ms=int(step.get("delay_ms", 100)),
                    confirm_token=st_token,
                    allow_self=allow_self,
                )
            else:
                res = {"ok": False, "error": f"Unknown batch step action at index {idx}: {st_action!r}"}

            executed.append({"step": idx + 1, "action": st_action, "ok": bool(res.get("ok"))})
            if not res.get("ok"):
                return {
                    "ok": False,
                    "halted_at_step": idx + 1,
                    "completed_steps": executed,
                    **{k: v for k, v in res.items() if k != "ok"},
                }, None

        scope = self.resolve_scope()
        obs, cap = self._build_post_action_observation(scope, return_mode=return_mode, settle_ms=settle_ms, quality=quality)
        return {
            "ok": True,
            "action": "execute_batch",
            "completed_steps": len(executed),
            **obs,
        }, cap
