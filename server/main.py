"""Zero-dependency Stdio MCP Server for Neon-Optimized Windows Computer Use.

Implements MCP JSON-RPC 2.0 over stdio (compatible with 2024-11-05 and 2025-03-26)
with a compact 8-tool schema designed to minimize per-turn context token overhead.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from typing import Any, Optional

# Allow sibling module imports regardless of caller's CWD
_SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
if _SERVER_DIR not in sys.path:
    sys.path.insert(0, _SERVER_DIR)

from capture import CaptureResult
from engine import NeonComputerUseEngine

SERVER_INFO = {
    "name": "neon-computer-use",
    "version": "1.0.0",
}

SUPPORTED_PROTOCOLS = {"2025-03-26", "2024-11-05"}

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "list_windows",
        "description": "List visible Windows apps (hwnd, process, title, size). Zero image tokens. Call first to locate your target app.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 25, "minimum": 1, "maximum": 60},
            },
        },
    },
    {
        "name": "focus_window",
        "description": "Activate and bind a target window (or 'desktop') as the active 0-1000 coordinate & capture scope.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title_contains": {"type": "string", "description": "Case-insensitive substring of window title or process name."},
                "hwnd": {"type": "integer", "description": "Exact window handle from list_windows."},
                "mode": {"type": "string", "enum": ["window", "desktop"], "default": "window"},
            },
        },
    },
    {
        "name": "inspect_ui",
        "description": "Zero-image-token Windows UI Automation inspection of the active scope. Returns numbered interactive elements (#id, role, name, value, 0-1000 center). Prefer this over capture_screen for standard apps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filter_text": {"type": "string", "default": "", "description": "Optional substring filter to find specific controls."},
                "max_elements": {"type": "integer", "default": 80, "minimum": 1, "maximum": 150},
                "max_depth": {"type": "integer", "default": 9, "minimum": 1, "maximum": 14},
            },
        },
    },
    {
        "name": "capture_screen",
        "description": "Capture the active window/desktop on demand with optional Set-of-Mark numbered UIA boxes, 0-1000 grid, region zoom [x1,y1,x2,y2], and diff skipping.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "quality": {"type": "string", "enum": ["low", "medium", "high"], "default": "medium"},
                "annotate": {"type": "boolean", "default": True, "description": "Overlay numbered UIA Set-of-Mark tags."},
                "grid": {"type": "boolean", "default": False, "description": "Overlay 0-1000 coordinate grid."},
                "region": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "Optional [x1, y1, x2, y2] zoom box in 0-1000 scope coords.",
                },
                "skip_if_unchanged": {"type": "boolean", "default": False, "description": "Skip image bytes if screen visually unchanged."},
            },
        },
    },
    {
        "name": "click",
        "description": "Click or hover via cached element_id (highest accuracy) OR 0-1000 normalized (x, y). Supports return_mode to avoid extra turns.",
        "inputSchema": {
            "type": "object",
            "required": ["intent"],
            "properties": {
                "intent": {"type": "string", "description": "Short reason for this action (audit & safety check)."},
                "element_id": {"type": "integer", "description": "Element #id from inspect_ui / capture_screen."},
                "x": {"type": "number", "minimum": 0, "maximum": 1000},
                "y": {"type": "number", "minimum": 0, "maximum": 1000},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "enum": [1, 2], "default": 1},
                "hover_only": {"type": "boolean", "default": False},
                "return_mode": {"type": "string", "enum": ["summary", "ui_tree", "screenshot", "som", "none"], "default": "summary"},
                "settle_ms": {"type": "integer", "default": 250, "minimum": 0, "maximum": 5000},
                "quality": {"type": "string", "enum": ["low", "medium", "high"], "default": "medium"},
                "confirm_token": {"type": "string", "description": "One-time token after explicit user approval."},
            },
        },
    },
    {
        "name": "type_text",
        "description": "Type Unicode/Japanese text reliably (IME-safe), optionally clicking element_id or (x, y) first.",
        "inputSchema": {
            "type": "object",
            "required": ["text", "intent"],
            "properties": {
                "text": {"type": "string"},
                "intent": {"type": "string"},
                "element_id": {"type": "integer"},
                "x": {"type": "number", "minimum": 0, "maximum": 1000},
                "y": {"type": "number", "minimum": 0, "maximum": 1000},
                "clear_first": {"type": "boolean", "default": False},
                "press_enter": {"type": "boolean", "default": False},
                "method": {"type": "string", "enum": ["auto", "unicode", "paste"], "default": "auto"},
                "return_mode": {"type": "string", "enum": ["summary", "ui_tree", "screenshot", "som", "none"], "default": "summary"},
                "settle_ms": {"type": "integer", "default": 250, "minimum": 0, "maximum": 5000},
                "confirm_token": {"type": "string"},
            },
        },
    },
    {
        "name": "keyboard_and_scroll",
        "description": "Send key_combination (e.g. 'Ctrl+S', 'Enter'), scroll, drag_and_drop (0-1000), or wait.",
        "inputSchema": {
            "type": "object",
            "required": ["action", "intent"],
            "properties": {
                "action": {"type": "string", "enum": ["key_combination", "scroll", "drag_and_drop", "wait"]},
                "intent": {"type": "string"},
                "keys": {"type": "string", "description": "For key_combination, e.g. 'Ctrl+C', 'Alt+Tab', 'Enter'."},
                "direction": {"type": "string", "enum": ["up", "down", "left", "right"], "default": "down"},
                "amount": {"type": "integer", "default": 3, "minimum": 1, "maximum": 30},
                "element_id": {"type": "integer"},
                "x": {"type": "number", "minimum": 0, "maximum": 1000},
                "y": {"type": "number", "minimum": 0, "maximum": 1000},
                "dest_x": {"type": "number", "minimum": 0, "maximum": 1000},
                "dest_y": {"type": "number", "minimum": 0, "maximum": 1000},
                "wait_ms": {"type": "integer", "default": 500, "minimum": 50, "maximum": 10000},
                "return_mode": {"type": "string", "enum": ["summary", "ui_tree", "screenshot", "som", "none"], "default": "summary"},
                "settle_ms": {"type": "integer", "default": 250, "minimum": 0, "maximum": 5000},
                "confirm_token": {"type": "string"},
            },
        },
    },
    {
        "name": "execute_batch",
        "description": "Run up to 10 deterministic UI steps in ONE turn (click/type_text/key_combination/scroll/drag_and_drop/wait) and capture one final state. Cuts turns & tokens by 2-4x.",
        "inputSchema": {
            "type": "object",
            "required": ["steps", "intent"],
            "properties": {
                "intent": {"type": "string"},
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10,
                    "items": {
                        "type": "object",
                        "required": ["action"],
                        "properties": {
                            "action": {"type": "string", "enum": ["click", "type_text", "key_combination", "scroll", "drag_and_drop", "wait"]},
                            "intent": {"type": "string"},
                            "element_id": {"type": "integer"},
                            "x": {"type": "number"},
                            "y": {"type": "number"},
                            "dest_x": {"type": "number"},
                            "dest_y": {"type": "number"},
                            "text": {"type": "string"},
                            "keys": {"type": "string"},
                            "button": {"type": "string"},
                            "clicks": {"type": "integer"},
                            "clear_first": {"type": "boolean"},
                            "press_enter": {"type": "boolean"},
                            "direction": {"type": "string"},
                            "amount": {"type": "integer"},
                            "wait_ms": {"type": "integer"},
                            "delay_ms": {"type": "integer"},
                            "confirm_token": {"type": "string"},
                        },
                    },
                },
                "return_mode": {"type": "string", "enum": ["summary", "ui_tree", "screenshot", "som", "none"], "default": "ui_tree"},
                "settle_ms": {"type": "integer", "default": 350, "minimum": 0, "maximum": 5000},
                "quality": {"type": "string", "enum": ["low", "medium", "high"], "default": "medium"},
                "confirm_token": {"type": "string"},
            },
        },
    },
]


class MCPStdioServer:
    """Minimal, spec-compliant JSON-RPC 2.0 MCP server over stdio."""

    def __init__(self, engine: Optional[NeonComputerUseEngine] = None) -> None:
        self.engine = engine or NeonComputerUseEngine()

    def _format_tool_result(
        self,
        payload: dict[str, Any],
        capture: Optional[CaptureResult],
    ) -> dict[str, Any]:
        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": json.dumps(payload, ensure_ascii=False),
            }
        ]
        if capture is not None and capture.image_b64 and not capture.skipped_image:
            content.append(
                {
                    "type": "image",
                    "data": capture.image_b64,
                    "mimeType": capture.mime_type,
                }
            )
        return {
            "content": content,
            "isError": not bool(payload.get("ok", True)) and not bool(payload.get("requires_confirmation")),
        }

    def dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        handlers = {
            "list_windows": lambda a: self.engine.list_windows(limit=a.get("limit", 25)),
            "focus_window": lambda a: self.engine.focus_window(
                title_contains=a.get("title_contains"),
                hwnd=a.get("hwnd"),
                mode=a.get("mode", "window"),
            ),
            "inspect_ui": lambda a: self.engine.inspect_ui(
                filter_text=a.get("filter_text", ""),
                max_elements=a.get("max_elements", 80),
                max_depth=a.get("max_depth", 9),
            ),
            "capture_screen": lambda a: self.engine.capture_screen(
                quality=a.get("quality", "medium"),
                annotate=a.get("annotate", True),
                grid=a.get("grid", False),
                region=a.get("region"),
                skip_if_unchanged=a.get("skip_if_unchanged", False),
            ),
            "click": lambda a: self.engine.click(
                intent=a["intent"],
                element_id=a.get("element_id"),
                x=a.get("x"),
                y=a.get("y"),
                button=a.get("button", "left"),
                clicks=a.get("clicks", 1),
                hover_only=a.get("hover_only", False),
                return_mode=a.get("return_mode", "summary"),
                settle_ms=a.get("settle_ms", 250),
                quality=a.get("quality", "medium"),
                confirm_token=a.get("confirm_token"),
            ),
            "type_text": lambda a: self.engine.type_text(
                text=a["text"],
                intent=a["intent"],
                element_id=a.get("element_id"),
                x=a.get("x"),
                y=a.get("y"),
                clear_first=a.get("clear_first", False),
                press_enter=a.get("press_enter", False),
                method=a.get("method", "auto"),
                return_mode=a.get("return_mode", "summary"),
                settle_ms=a.get("settle_ms", 250),
                confirm_token=a.get("confirm_token"),
            ),
            "keyboard_and_scroll": lambda a: self.engine.keyboard_and_scroll(
                action=a["action"],
                intent=a["intent"],
                keys=a.get("keys"),
                direction=a.get("direction", "down"),
                amount=a.get("amount", 3),
                element_id=a.get("element_id"),
                x=a.get("x"),
                y=a.get("y"),
                dest_x=a.get("dest_x"),
                dest_y=a.get("dest_y"),
                wait_ms=a.get("wait_ms", 500),
                return_mode=a.get("return_mode", "summary"),
                settle_ms=a.get("settle_ms", 250),
                confirm_token=a.get("confirm_token"),
            ),
            "execute_batch": lambda a: self.engine.execute_batch(
                steps=a["steps"],
                intent=a["intent"],
                return_mode=a.get("return_mode", "ui_tree"),
                settle_ms=a.get("settle_ms", 350),
                quality=a.get("quality", "medium"),
                confirm_token=a.get("confirm_token"),
            ),
        }
        fn = handlers.get(name)
        if fn is None:
            return {
                "content": [{"type": "text", "text": json.dumps({"ok": False, "error": f"Unknown tool: {name}"})}],
                "isError": True,
            }
        try:
            payload, cap = fn(args or {})
            return self._format_tool_result(payload, cap)
        except Exception as exc:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False),
                    }
                ],
                "isError": True,
            }

    def handle_message(self, msg: dict[str, Any]) -> Optional[dict[str, Any]]:
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        # Notifications have no id and expect no response
        if req_id is None:
            return None

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or "2024-11-05")
            proto = client_proto if client_proto in SUPPORTED_PROTOCOLS else "2024-11-05"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SCHEMA}}

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments") or {}
            result = self.dispatch_tool(tool_name, tool_args)
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def run_stdio(self) -> None:
        stdin = sys.stdin
        stdout = sys.stdout
        try:
            for raw_line in stdin:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError as exc:
                    err = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    }
                    stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
                    stdout.flush()
                    continue

                resp = self.handle_message(msg)
                if resp is not None:
                    stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    stdout.flush()
        finally:
            self.engine.close()


def main() -> None:
    # Ensure UTF-8 stdio on Windows
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    server = MCPStdioServer()
    try:
        server.run_stdio()
    except KeyboardInterrupt:
        pass
    except Exception:
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
