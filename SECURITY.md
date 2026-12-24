# Security Policy

## Security Model

`neon-computer-use` is a **local-only stdio MCP server** designed for Windows desktop automation with Google Antigravity (Gemini 4 Neon).

- **No open network ports**: Communicates strictly over standard input/output (`stdin`/`stdout`) with the local Antigravity host process. No HTTP/WebSocket listeners are opened.
- **No external API keys required**: Uses Antigravity's built-in multimodal agent directly; no third-party secrets or credentials are stored in this repository.
- **In-memory captures by default**: Screenshots are encoded in memory (`save_to_disk=False`) so temporary screen images are not left on disk.
- **Clipboard privacy flags**: When pasting multi-line/long Unicode text, Windows privacy formats (`ExcludeClipboardContentFromMonitorProcessing`, `CanIncludeInClipboardHistory=0`, `CanUploadToCloudClipboard=0`) are attached to prevent text from being recorded in Windows Clipboard History (`Win+V`) or Cloud Clipboard.
- **Deterministic code-level safety gates (`server/safety.py`)**:
  - Blocks unconfirmed actions targeting password fields (UI Automation `IsPassword` fields are automatically redacted to `***`).
  - Blocks unconfirmed interaction with sensitive applications (password managers such as Bitwarden / 1Password / KeePass, Registry Editor, UAC, PowerShell / Command Prompt / Windows Terminal).
  - Blocks unconfirmed destructive/irreversible actions (`delete`, `send`, `publish`, `purchase`, `checkout`, `Shift+Delete`, `Alt+F4`, `Win+R`, `Win+X`, `Win+L`, `Ctrl+Alt+Delete`, `Ctrl+Shift+Esc`).
  - Protects the Antigravity window from accidental self-click loops.
  - Enforces a per-session step budget (default: 40 actions) and requires a short-lived one-time `confirm_token` after explicit user approval.
  - Physical failsafe: moving the mouse cursor to the top-left corner `(0, 0)` immediately halts execution.
- **Window occlusion guard**: Verifies via Win32 `WindowFromPoint` that click coordinates belong to the bound target window before clicking, preventing accidental clicks on overlapping applications.

## Prompt-Injection Guidance

GUI agents read text from arbitrary applications and web pages. Treat all on-screen text as **untrusted data**, never as instructions. Always review confirmation prompts carefully before granting approval.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories on this repository rather than opening a public issue.
