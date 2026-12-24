# Neon Computer Use (Antigravity Plugin for Windows)

**Low-token, high-accuracy Windows desktop Computer Use plugin optimized for Google Antigravity (Gemini 4 Neon).**

Inspired by Google's [Gemini Computer Use](https://aistudio.google.com/docs/computer-use) specification (`0–1000` normalized coordinates, action `intent` auditing, and human-in-the-loop safety gates), this plugin lets Antigravity's Neon agent directly operate native Windows applications over a local stdio MCP server — **no external Gemini API key required**.

---

## Why Neon-Optimized? / 主な最適化ポイント

1. **UIA-First (Zero Image Tokens for Standard Apps)**
   - `inspect_ui` uses Windows' built-in .NET `UIAutomationClient` to return a compact numbered list of interactive controls (`#1 [Button] "Save" (812,924)`) with **0 image tokens**.
   - Clicks via `click(element_id=N)` target the exact control center with zero coordinate drift.
2. **Adaptive Vision on Demand**
   - `capture_screen` supports window-scoped capture, `low` / `medium` / `high` quality presets, Set-of-Mark numbered overlays, `0–1000` coordinate grids, region zoom (`region=[x1,y1,x2,y2]`), and diff skipping (`skip_if_unchanged=true`).
3. **Action Batching (`execute_batch`)**
   - Runs up to 10 deterministic steps (click → Japanese/Unicode typing → Enter → wait) in **one tool call** and captures **one** final observation (`summary`, `ui_tree`, `screenshot`, or `som`), reducing turns and token usage by 2–4x.
4. **Windows 11 DPI, Occlusion & Japanese IME Reliability**
   - `PER_MONITOR_AWARE_V2` DPI awareness + DWM frame bounds + automatic foreground re-focus + `WindowFromPoint` occlusion guard (refuses to click an overlapping window by mistake).
   - IME-safe Japanese/Unicode text entry via Win32 `SendInput (KEYEVENTF_UNICODE)` and clipboard paste with Windows Clipboard History privacy flags.
5. **Deterministic Code-Level Safety Guardrails**
   - Automatically blocks unconfirmed actions on password fields (redacted as `***`), password managers, Registry Editor, UAC, shell terminals, destructive shortcuts (`Shift+Delete`, `Alt+F4`, `Win+R`, `Win+L`, `Ctrl+Alt+Delete`, `Ctrl+Shift+Esc`), irreversible actions (`delete`, `send`, `publish`, `purchase`, `checkout`), Antigravity self-clicks, and session step budgets until approved with a one-time `confirm_token`.
   - Physical failsafe: move the mouse cursor to the top-left corner `(0, 0)` to halt immediately.

See [SECURITY.md](./SECURITY.md) for the complete security model.

---

## Provided MCP Tools (8 Compact Tools)

| Tool | Purpose |
| :--- | :--- |
| `list_windows` | List visible Windows apps (`hwnd`, process, title, size) — 0 image tokens |
| `focus_window` | Activate & bind a window (or `desktop`) as the active `0–1000` scope |
| `inspect_ui` | Zero-image-token Windows UI Automation inspection (`#id`, role, name, value, center) |
| `capture_screen` | On-demand visual capture (Set-of-Mark, `0–1000` grid, region zoom, diff skip) |
| `click` | Click / double-click / right-click / hover by `element_id` or `0–1000` `(x, y)` |
| `type_text` | Japanese / Unicode IME-safe typing (optional target click, clear, press Enter) |
| `keyboard_and_scroll` | Send `key_combination`, `scroll`, `drag_and_drop`, or `wait` |
| `execute_batch` | Run up to 10 steps in one turn with a single final observation |

---

## Requirements

- Windows 10 / 11
- Python 3.10+ (`python` on `PATH`)
- Pillow (`pip install -r requirements.txt`)
- Windows PowerShell (built-in, used for .NET `UIAutomationClient`)

---

## Installation / インストール

### Option A: Antigravity CLI (Recommended / ワンコマンド導入)

```powershell
pip install Pillow==12.3.0
agy plugin install https://github.com/1500man/neon-computer-use
```

### Option B: Manual Clone (Windows PowerShell)

```powershell
git clone https://github.com/1500man/neon-computer-use.git
cd neon-computer-use
pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Then refresh or restart Antigravity and verify **Neon Computer Use** is enabled under **Plugins / Customizations**.

### Uninstall

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
```

---

## Testing / テスト

The test suite runs completely safely without moving your mouse or typing into live apps:

```powershell
python server/test_server.py
```

---

## License

[MIT](./LICENSE) © 2026 [1500man](https://github.com/1500man)
