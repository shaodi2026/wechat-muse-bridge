"""Privacy protection (personal Pro basics + enterprise vault crypto).

Privacy red lines (also in README): only data the user voluntarily imports
is processed; no third-party data scraping; no bank passwords stored;
local-first storage; everything exportable and deletable.

Features:
- Masking: amounts, ID numbers, phone numbers, bank cards masked in
  briefings/logs by default; user may enable full display.
- Anti-peek mode: briefings show summaries only, never raw message text.
- Recall alerts: track recalled messages and notify the owner.
- Encrypted storage: PBKDF2-HMAC-SHA256 key derivation from a user
  passphrase + AES-128-ECB encrypt-then-MAC (HMAC-SHA256 tag) at rest.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

from .. import aes

_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_CARD_RE = re.compile(r"(?<!\d)\d{16,19}(?!\d)")
_AMOUNT_RE = re.compile(r"(¥|￥|CNY|RMB)?\s*(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})|\d+(?:\.\d{1,2})?)\s*(元|块)?")


def mask_phone(text: str) -> str:
    return _PHONE_RE.sub(lambda m: m.group(0)[:3] + "****" + m.group(0)[-4:], text)


def mask_id_number(text: str) -> str:
    return _ID_RE.sub(lambda m: m.group(0)[:4] + "**********" + m.group(0)[-4:], text)


def mask_bank_card(text: str) -> str:
    def repl(m):
        s = m.group(0)
        return s[:4] + "*" * (len(s) - 8) + s[-4:]
    return _CARD_RE.sub(repl, text)


def mask_amounts(text: str) -> str:
    """Mask amounts that carry a currency marker (avoids masking counts)."""
    def repl(m):
        if not (m.group(1) or m.group(3)):
            return m.group(0)
        return "¥***"
    return _AMOUNT_RE.sub(repl, text)


def mask_sensitive(text: str) -> str:
    text = mask_id_number(text)
    text = mask_bank_card(text)
    text = mask_phone(text)
    text = mask_amounts(text)
    return text


class PrivacyMode:
    """Display policy: masking on/off, anti-peek on/off."""

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "privacy.json"
        self.masking = True
        self.anti_peek = False
        self.full_amounts = False
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self.masking = bool(d.get("masking", True))
                self.anti_peek = bool(d.get("anti_peek", False))
                self.full_amounts = bool(d.get("full_amounts", False))
            except (json.JSONDecodeError, OSError):
                pass

    def _save(self) -> None:
        self.path.write_text(json.dumps({
            "masking": self.masking, "anti_peek": self.anti_peek,
            "full_amounts": self.full_amounts}), encoding="utf-8")

    def set_masking(self, on: bool) -> None:
        self.masking = on
        self._save()

    def set_anti_peek(self, on: bool) -> None:
        self.anti_peek = on
        self._save()

    def set_full_amounts(self, on: bool) -> None:
        self.full_amounts = on
        self._save()

    def render(self, text: str) -> str:
        if not self.masking:
            return text
        out = mask_id_number(mask_bank_card(mask_phone(text)))
        if not self.full_amounts:
            out = mask_amounts(out)
        return out

    def briefing_line(self, sender: str, text: str) -> str:
        """Anti-peek: summary only, no raw text."""
        if self.anti_peek:
            return f"{sender} 发来一条消息（{len(text)} 字，防窥屏模式不显示原文）"
        return f"{sender}: {self.render(text)}"


class RecallTracker:
    """Track message recalls and produce owner alerts."""

    def __init__(self, data_dir: str | Path, clock=time.time):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "recalls.json"
        self._clock = clock
        self.events: list[dict] = []
        if self.path.exists():
            try:
                self.events = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.events = []

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.events, ensure_ascii=False), encoding="utf-8")

    def record_recall(self, sender: str, msg_id: str, preview: str = "") -> dict:
        ev = {"sender": sender, "msg_id": msg_id, "preview": preview[:50],
              "ts": self._clock(), "notified": False}
        self.events.append(ev)
        self._save()
        return ev

    def pending_alerts(self) -> list[dict]:
        out = [e for e in self.events if not e["notified"]]
        for e in out:
            e["notified"] = True
        if out:
            self._save()
        return out

    def alert_text(self, ev: dict, privacy: PrivacyMode | None = None) -> str:
        preview = ev.get("preview", "")
        if privacy:
            preview = privacy.render(preview)
        return f"撤回提醒：{ev['sender']} 撤回了一条消息（原内容预览：{preview}）"


# ------------------------------------------------------- encrypted storage

class VaultCryptoError(Exception):
    pass


def derive_key(passphrase: str, salt: bytes, iterations: int = 200_000) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt,
                               iterations, dklen=32)


def encrypt_blob(passphrase: str, plaintext: bytes) -> bytes:
    """Format: salt(16) | ciphertext | hmac_tag(32). Encrypt-then-MAC."""
    salt = secrets.token_bytes(16)
    material = derive_key(passphrase, salt)
    enc_key, mac_key = material[:16], material[16:]
    ct = aes.encrypt_ecb(enc_key, plaintext)
    tag = hmac.new(mac_key, salt + ct, hashlib.sha256).digest()
    return salt + ct + tag


def decrypt_blob(passphrase: str, blob: bytes) -> bytes:
    if len(blob) < 16 + 16 + 32:
        raise VaultCryptoError("blob too short")
    salt, ct, tag = blob[:16], blob[16:-32], blob[-32:]
    material = derive_key(passphrase, salt)
    enc_key, mac_key = material[:16], material[16:]
    expected = hmac.new(mac_key, salt + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, tag):
        raise VaultCryptoError("wrong passphrase or corrupted data")
    try:
        return aes.decrypt_ecb(enc_key, ct)
    except ValueError as e:
        raise VaultCryptoError(f"decryption failed: {e}")


class EncryptedStore:
    """Passphrase-encrypted JSON store for chat records / vault data."""

    def __init__(self, data_dir: str | Path, passphrase: str, name: str = "vault"):
        if not passphrase:
            raise VaultCryptoError("passphrase required")
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / f"{name}.enc"
        self._passphrase = passphrase

    def save(self, data: dict) -> None:
        blob = encrypt_blob(self._passphrase,
                            json.dumps(data, ensure_ascii=False).encode("utf-8"))
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, blob)
            os.fsync(fd)
        finally:
            os.close(fd)

    def load(self) -> dict:
        if not self.path.exists():
            return {}
        raw = decrypt_blob(self._passphrase, self.path.read_bytes())
        return json.loads(raw.decode("utf-8"))

    def wipe(self) -> None:
        if self.path.exists():
            self.path.unlink()
