"""Safety gate, confirmation tokens, step budget, and audit logger for Neon Computer Use."""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Optional

SENSITIVE_KEYWORDS_RE = re.compile(
    r"(削除|完全削除|ゴミ箱を空|初期化|フォーマット|アンインストール|購入|注文を確定|決済|支払|振込|送金|"
    r"送信|投稿|公開|退会|解約|パスワード|管理者|権限昇格|"
    r"\bdelete\b|\bremove permanently\b|\bformat\b|\buninstall\b|\bpurchase\b|\bcheckout\b|"
    r"\bpay now\b|\bbuy now\b|\bplace order\b|\btransfer\b|\bsend\b|\bpublish\b|\bpost\b|"
    r"\bpassword\b|\bcredential\b|\bbanking\b|\breset pc\b)",
    re.IGNORECASE,
)

DANGEROUS_COMBOS = {
    "shift+delete",
    "shift+del",
    "ctrl+alt+delete",
    "ctrl+alt+del",
    "ctrl+shift+esc",
    "ctrl+shift+escape",
    "win+r",
    "win+x",
    "win+l",
    "alt+f4",
}

SELF_PROTECT_RE = re.compile(r"(antigravity|gemini.*app)", re.IGNORECASE)

PROTECTED_APP_RE = re.compile(
    r"(bitwarden|1password|keepass|lastpass|dashlane|keeper|credential manager|資格情報マネージャー|"
    r"regedit|レジストリ エディター|user account control|ユーザー アカウント制御|"
    r"powershell|pwsh|cmd\.exe|windowsterminal|command prompt|コマンド プロンプト)",
    re.IGNORECASE,
)


@dataclass
class SafetyVerdict:
    allowed: bool
    reason: str = ""
    risk_category: str = ""
    confirm_token: Optional[str] = None


class SafetyGuard:
    """Enforces HITL confirmation gates, Antigravity self-protection, step caps, and audit logging."""

    def __init__(self, max_steps: int = 40, audit_dir: Optional[str] = None) -> None:
        self.max_steps = max_steps
        self.step_count = 0
        self._pending_tokens: dict[str, tuple[str, float]] = {}
        base = audit_dir or os.path.join(
            os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
            "neon-computer-use",
        )
        os.makedirs(base, exist_ok=True)
        self.audit_path = os.path.join(base, "audit.jsonl")

    def reset_budget(self) -> None:
        self.step_count = 0

    def _cleanup_tokens(self) -> None:
        now = time.time()
        expired = [tok for tok, (_, exp) in self._pending_tokens.items() if exp < now]
        for tok in expired:
            self._pending_tokens.pop(tok, None)

    def _consume_token(self, token: Optional[str], signature: str) -> bool:
        if not token:
            return False
        self._cleanup_tokens()
        entry = self._pending_tokens.get(token)
        if not entry:
            return False
        saved_sig, exp = entry
        if exp < time.time() or saved_sig != signature:
            return False
        self._pending_tokens.pop(token, None)
        return True

    def _issue_token(self, signature: str, ttl_s: float = 120.0) -> str:
        self._cleanup_tokens()
        token = f"confirm-{secrets.token_hex(4)}"
        self._pending_tokens[token] = (signature, time.time() + ttl_s)
        return token

    def evaluate(
        self,
        action: str,
        intent: str,
        target_label: str = "",
        window_title: str = "",
        process_name: str = "",
        key_combo: str = "",
        is_password_field: bool = False,
        allow_self: bool = False,
        confirm_token: Optional[str] = None,
    ) -> SafetyVerdict:
        # 1. Step budget check
        if self.step_count >= self.max_steps:
            sig = f"budget:{action}"
            if self._consume_token(confirm_token, sig):
                self.step_count = 0
            else:
                return SafetyVerdict(
                    allowed=False,
                    risk_category="step_budget_exceeded",
                    reason=(
                        f"Safety step budget reached ({self.step_count}/{self.max_steps} actions). "
                        "Ask the user to confirm continuing before re-calling with confirm_token."
                    ),
                    confirm_token=self._issue_token(sig),
                )

        # 2. Protect Antigravity itself from accidental self-click loops.
        # Prefer process_name when available so browser tabs mentioning "Antigravity" are not false positives.
        is_self_window = (
            bool(SELF_PROTECT_RE.search(process_name))
            if process_name
            else bool(window_title and SELF_PROTECT_RE.search(window_title))
        )
        if not allow_self and is_self_window:
            sig = f"self:{action}:{window_title[:40]}"
            if not self._consume_token(confirm_token, sig):
                return SafetyVerdict(
                    allowed=False,
                    risk_category="self_protection",
                    reason=(
                        f"Active target window looks like Antigravity ('{window_title}'). "
                        "Focus another application window first, or ask the user to confirm."
                    ),
                    confirm_token=self._issue_token(sig),
                )

        # 3. Protected high-risk applications (password managers, terminals, regedit, UAC)
        app_context = f"{process_name} | {window_title}"
        app_match = PROTECTED_APP_RE.search(app_context)
        if app_match and action != "wait":
            matched_app = app_match.group(0)
            sig = f"app:{action}:{matched_app.lower()}"
            if not self._consume_token(confirm_token, sig):
                return SafetyVerdict(
                    allowed=False,
                    risk_category="protected_app",
                    reason=(
                        f"Target window appears to be a sensitive/privileged application ('{matched_app}'). "
                        "Ask the user for explicit approval before interacting with it."
                    ),
                    confirm_token=self._issue_token(sig),
                )

        # 4. Password field protection
        if is_password_field:
            sig = f"password:{action}:{target_label[:30]}"
            if not self._consume_token(confirm_token, sig):
                return SafetyVerdict(
                    allowed=False,
                    risk_category="credential_entry",
                    reason=(
                        "Target control is marked as a password field. "
                        "Ask the user to enter credentials themselves or explicitly confirm."
                    ),
                    confirm_token=self._issue_token(sig),
                )

        # 4. Dangerous keyboard shortcut protection
        if key_combo:
            norm_combo = "+".join(p.strip().lower() for p in key_combo.replace("-", "+").split("+") if p.strip())
            if norm_combo in DANGEROUS_COMBOS:
                sig = f"combo:{norm_combo}"
                if not self._consume_token(confirm_token, sig):
                    return SafetyVerdict(
                        allowed=False,
                        risk_category="dangerous_shortcut",
                        reason=(
                            f"Keyboard shortcut '{key_combo}' can close apps, delete files, or invoke OS dialogs. "
                            "Ask the user to confirm before re-calling with confirm_token."
                        ),
                        confirm_token=self._issue_token(sig),
                    )

        # 5. High-risk target/intent keywords (delete, send, purchase, pay, publish, etc.)
        combined_text = f"{target_label} | {intent}"
        match = SENSITIVE_KEYWORDS_RE.search(combined_text)
        if match:
            matched_word = match.group(0)
            sig = f"sensitive:{action}:{matched_word.lower()}:{target_label[:30]}"
            if not self._consume_token(confirm_token, sig):
                return SafetyVerdict(
                    allowed=False,
                    risk_category="sensitive_action",
                    reason=(
                        f"Potentially irreversible or sensitive action detected ('{matched_word}') "
                        f"on '{target_label or window_title or 'screen'}'. "
                        "Ask the user for explicit approval before re-calling with confirm_token."
                    ),
                    confirm_token=self._issue_token(sig),
                )

        return SafetyVerdict(allowed=True)

    def record_action(self, action: str, intent: str, details: dict[str, Any], ok: bool) -> None:
        if ok:
            self.step_count += 1
        sanitized = {k: ("***" if "password" in k.lower() else v) for k, v in details.items()}
        entry = {
            "ts": round(time.time(), 3),
            "step": self.step_count,
            "action": action,
            "intent": intent,
            "ok": ok,
            "details": sanitized,
        }
        try:
            with open(self.audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass
