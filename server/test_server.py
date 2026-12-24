"""Unit and end-to-end stdio MCP protocol tests for neon-computer-use.

Runs completely safely without moving the user's real mouse or typing into live apps.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from capture import ScreenCapturer
from engine import ActiveScope, NeonComputerUseEngine
from main import MCPStdioServer, TOOLS_SCHEMA
from safety import SafetyGuard
from uia_bridge import UIElement
from win32_input import Rect, denormalize_point, normalize_point, parse_key_combination


class TestCoordinatesAndKeys(unittest.TestCase):
    def test_denormalize_and_normalize_roundtrip(self) -> None:
        scope = Rect(left=100, top=200, right=1100, bottom=700)  # 1000x500
        px, py = denormalize_point(500, 500, scope)
        self.assertIn(px, (599, 600))
        self.assertIn(py, (449, 450))
        nx, ny = normalize_point(px, py, scope)
        self.assertAlmostEqual(nx, 500, delta=2)
        self.assertAlmostEqual(ny, 500, delta=2)

    def test_denormalize_clamps_out_of_bounds(self) -> None:
        scope = Rect(0, 0, 1920, 1080)
        self.assertEqual(denormalize_point(-50, 1500, scope), (0, 1079))

    def test_parse_key_combination(self) -> None:
        self.assertEqual(parse_key_combination("Ctrl+Shift+S"), [0x11, 0x10, ord("S")])
        self.assertEqual(parse_key_combination("Enter"), [0x0D])
        with self.assertRaises(ValueError):
            parse_key_combination("NonExistentKey")


class TestSafetyGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.guard = SafetyGuard(max_steps=3, audit_dir=self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_allows_safe_action(self) -> None:
        v = self.guard.evaluate(action="click", intent="Open File menu", target_label="File", window_title="Notepad")
        self.assertTrue(v.allowed)

    def test_blocks_japanese_and_english_sensitive_actions_with_token(self) -> None:
        v1 = self.guard.evaluate(action="click", intent="メールを送信する", target_label="送信", window_title="Mail")
        self.assertFalse(v1.allowed)
        self.assertEqual(v1.risk_category, "sensitive_action")
        self.assertIsNotNone(v1.confirm_token)

        # Wrong token still blocked
        v_bad = self.guard.evaluate(
            action="click", intent="メールを送信する", target_label="送信", window_title="Mail", confirm_token="bad-token"
        )
        self.assertFalse(v_bad.allowed)

        # Valid token succeeds once, then is consumed
        v_ok = self.guard.evaluate(
            action="click", intent="メールを送信する", target_label="送信", window_title="Mail", confirm_token=v1.confirm_token
        )
        self.assertTrue(v_ok.allowed)

        v_reuse = self.guard.evaluate(
            action="click", intent="メールを送信する", target_label="送信", window_title="Mail", confirm_token=v1.confirm_token
        )
        self.assertFalse(v_reuse.allowed)

    def test_blocks_self_window_and_dangerous_shortcuts_and_passwords(self) -> None:
        self.assertEqual(
            self.guard.evaluate(action="click", intent="Click tab", window_title="Google Antigravity", process_name="Antigravity.exe").risk_category,
            "self_protection",
        )
        # Browser page mentioning "Antigravity" in its title must NOT be blocked by self_protection
        self.assertTrue(
            self.guard.evaluate(action="click", intent="Refresh page", window_title="Google Antigravity Docs - Vivaldi", process_name="vivaldi.exe").allowed
        )
        self.assertEqual(
            self.guard.evaluate(action="key_combination", intent="Delete file", key_combo="Shift+Delete", window_title="Explorer").risk_category,
            "dangerous_shortcut",
        )
        self.assertEqual(
            self.guard.evaluate(action="type_text", intent="Type secret", is_password_field=True, window_title="App").risk_category,
            "credential_entry",
        )
        self.assertEqual(
            self.guard.evaluate(action="type_text", intent="Run command", window_title="Windows PowerShell", process_name="powershell.exe").risk_category,
            "protected_app",
        )
        self.assertEqual(
            self.guard.evaluate(action="click", intent="Open vault", window_title="Bitwarden", process_name="Bitwarden.exe").risk_category,
            "protected_app",
        )

    def test_step_budget_limit(self) -> None:
        for i in range(3):
            self.guard.record_action("click", f"step {i}", {}, ok=True)
        v = self.guard.evaluate(action="click", intent="step 4", window_title="Notepad")
        self.assertFalse(v.allowed)
        self.assertEqual(v.risk_category, "step_budget_exceeded")


class TestCaptureAndSoM(unittest.TestCase):
    def test_capture_som_grid_and_skip_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cap = ScreenCapturer(temp_dir=tmp)
            img1 = Image.new("RGB", (1280, 720), color=(240, 244, 248))
            ImageDraw.Draw(img1).rectangle([100, 100, 300, 160], fill=(30, 64, 175))
            scope = Rect(0, 0, 1280, 720)
            elements = [
                UIElement(
                    id=1,
                    role="Button",
                    name="Save",
                    automation_id="btnSave",
                    value="",
                    enabled=True,
                    focused=False,
                    is_password=False,
                    rect=Rect(100, 100, 300, 160),
                    norm_x=156,
                    norm_y=181,
                )
            ]

            with patch.object(cap, "grab_rect", return_value=img1):
                r1 = cap.capture(scope, quality="low", annotate_elements=elements, draw_grid=True)
                self.assertTrue(r1.screen_changed)
                self.assertFalse(r1.skipped_image)
                self.assertIsNone(r1.saved_path)  # default save_to_disk=False leaves no temp screenshot
                self.assertEqual(os.listdir(tmp), [])
                self.assertLessEqual(max(r1.width, r1.height), 768)
                self.assertIsNotNone(r1.image_b64)
                raw = base64.b64decode(r1.image_b64 or "")
                self.assertGreater(len(raw), 500)

                # Second identical frame with skip_if_unchanged=True should emit 0 image bytes
                r2 = cap.capture(scope, quality="low", skip_if_unchanged=True)
                self.assertFalse(r2.screen_changed)
                self.assertTrue(r2.skipped_image)
                self.assertIsNone(r2.image_b64)
                self.assertEqual(r2.bytes_size, 0)


class TestEngineBatchAndMockedActions(unittest.TestCase):
    def test_execute_batch_and_safety_halt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_uia = MagicMock()
            fake_uia.inspect.return_value = ([], None, {"uia_ok": True})
            fake_cap = MagicMock()
            fake_cap.compute_screen_changed.return_value = (True, 0.12)
            guard = SafetyGuard(max_steps=20, audit_dir=tmp)
            eng = NeonComputerUseEngine(uia=fake_uia, capturer=fake_cap, safety=guard, enable_failsafe=False)

            scope = ActiveScope(mode="window", hwnd=12345, title="Untitled - Notepad", process="notepad.exe", rect=Rect(0, 0, 1000, 800))
            with patch.object(eng, "resolve_scope", return_value=scope), \
                 patch("engine.is_window_foreground", return_value=True), \
                 patch("engine.is_point_owned_by_window", return_value=True), \
                 patch("engine.click_pixel") as mock_click, \
                 patch("engine.send_unicode_text", return_value="unicode_sendinput") as mock_type, \
                 patch("engine.send_key_combination") as mock_key:
                res, cap_res = eng.execute_batch(
                    intent="Type Japanese note and save",
                    steps=[
                        {"action": "click", "x": 500, "y": 500, "delay_ms": 0},
                        {"action": "type_text", "text": "こんにちはNeon", "press_enter": True, "delay_ms": 0},
                        {"action": "key_combination", "keys": "Ctrl+S", "delay_ms": 0},
                    ],
                    return_mode="summary",
                    settle_ms=0,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["completed_steps"], 3)
                self.assertIsNone(cap_res)
                mock_click.assert_called_once()
                mock_type.assert_called_once()
                self.assertEqual(mock_key.call_count, 2)  # Enter + Ctrl+S

                # Batch should halt immediately when hitting a sensitive step
                res_block, _ = eng.execute_batch(
                    intent="Delete permanently",
                    steps=[
                        {"action": "click", "x": 200, "y": 200, "intent": "Select item", "delay_ms": 0},
                        {"action": "key_combination", "keys": "Shift+Delete", "intent": "Permanently delete", "delay_ms": 0},
                    ],
                    return_mode="summary",
                    settle_ms=0,
                )
                self.assertFalse(res_block["ok"])
                self.assertTrue(res_block["requires_confirmation"])
                self.assertEqual(res_block["halted_at_step"], 2)

    def test_auto_refocus_and_occlusion_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_uia = MagicMock()
            fake_cap = MagicMock()
            fake_cap.compute_screen_changed.return_value = (True, 0.2)
            guard = SafetyGuard(max_steps=20, audit_dir=tmp)
            eng = NeonComputerUseEngine(uia=fake_uia, capturer=fake_cap, safety=guard, enable_failsafe=False)
            scope = ActiveScope(mode="window", hwnd=999, title="Edge", process="msedge.exe", rect=Rect(0, 0, 1000, 800))

            # Case 1: window lost focus (e.g., permission dialog), auto-refocuses and clicks
            with patch.object(eng, "resolve_scope", return_value=scope), \
                 patch("engine.is_window_foreground", return_value=False), \
                 patch("engine.is_point_owned_by_window", return_value=True), \
                 patch("engine.activate_window", return_value=True) as mock_act, \
                 patch("engine.click_pixel") as mock_click:
                res, _ = eng.click(intent="Click New Tab", x=150, y=20, return_mode="summary", settle_ms=0)
                self.assertTrue(res["ok"])
                mock_act.assert_called_once_with(999)
                mock_click.assert_called_once()

            # Case 2: point remains occluded even after re-focus -> refuses to click wrong window
            with patch.object(eng, "resolve_scope", return_value=scope), \
                 patch("engine.is_window_foreground", return_value=True), \
                 patch("engine.is_point_owned_by_window", return_value=False), \
                 patch("engine.activate_window", return_value=False), \
                 patch("engine.click_pixel") as mock_click:
                res, _ = eng.click(intent="Click New Tab", x=150, y=20, return_mode="summary", settle_ms=0)
                self.assertFalse(res["ok"])
                self.assertTrue(res.get("occluded"))
                mock_click.assert_not_called()


class TestMCPStdioSubprocess(unittest.TestCase):
    def test_real_stdio_handshake_and_tools_list(self) -> None:
        main_py = os.path.join(SERVER_DIR, "main.py")
        proc = subprocess.Popen(
            [sys.executable, main_py],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_windows", "arguments": {"limit": 5}}},
            ]
            for req in requests:
                proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            proc.stdin.close()

            lines = [ln.strip() for ln in proc.stdout.readlines() if ln.strip()]
            self.assertEqual(len(lines), 4)  # notification produces no reply
            r_init, r_ping, r_list, r_wins = [json.loads(ln) for ln in lines]

            self.assertEqual(r_init["result"]["protocolVersion"], "2025-03-26")
            self.assertEqual(r_init["result"]["serverInfo"]["name"], "neon-computer-use")
            self.assertEqual(r_ping["result"], {})
            tool_names = [t["name"] for t in r_list["result"]["tools"]]
            self.assertEqual(len(tool_names), len(TOOLS_SCHEMA))
            self.assertIn("inspect_ui", tool_names)
            self.assertIn("execute_batch", tool_names)

            wins_payload = json.loads(r_wins["result"]["content"][0]["text"])
            self.assertTrue(wins_payload["ok"])
            self.assertIn("dpi_mode", wins_payload)
        finally:
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.terminate()
            proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
