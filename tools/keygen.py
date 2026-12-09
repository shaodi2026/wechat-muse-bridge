#!/usr/bin/env python3
"""Seller-side license key tool. NEVER ship the private key in the repo.

Usage:
  python3 tools/keygen.py genkey --bits 2048 --out seller-private-key.json
  python3 tools/keygen.py issue --key seller-private-key.json --type lifetime
  python3 tools/keygen.py issue --key seller-private-key.json --type monthly --days 30

Pure-Python RSA (Miller-Rabin prime search + PKCS#1 v1.5 SHA-256 signing).
The public key (n, e) printed by `genkey` goes into license.py constants.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import sys
import time
import uuid

PRODUCT = "wechat-muse-bridge-pro"
_SHA256_DIGESTINFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def _is_probable_prime(n: int, rounds: int = 24) -> bool:
    if n < 2:
        return False
    small = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37]
    for p in small:
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _gen_prime(bits: int) -> int:
    while True:
        cand = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_probable_prime(cand):
            return cand


def genkey(bits: int = 2048) -> dict:
    e = 65537
    while True:
        p = _gen_prime(bits // 2)
        q = _gen_prime(bits // 2)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        try:
            d = pow(e, -1, phi)
        except ValueError:
            continue
        return {"n": p * q, "e": e, "d": d, "p": p, "q": q, "bits": bits}


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def issue(key: dict, kind: str, days: int = 30) -> str:
    now = time.time()
    payload = {
        "product": PRODUCT,
        "type": kind,
        "id": uuid.uuid4().hex[:16],
        "iat": int(now),
        "exp": int(now + days * 86400) if kind.endswith("_monthly") else 0,
    }
    payload_raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    digest = hashlib.sha256(payload_raw).digest()
    tail = _SHA256_DIGESTINFO_PREFIX + digest
    k = (key["n"].bit_length() + 7) // 8
    ps = b"\xff" * (k - len(tail) - 3)
    em = b"\x00\x01" + ps + b"\x00" + tail
    sig = pow(int.from_bytes(em, "big"), key["d"], key["n"]).to_bytes(k, "big")
    return f"{_b64u(payload_raw)}.{_b64u(sig)}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("genkey")
    g.add_argument("--bits", type=int, default=2048)
    g.add_argument("--out", default="seller-private-key.json")
    i = sub.add_parser("issue")
    i.add_argument("--key", required=True)
    i.add_argument("--type", choices=["personal_monthly", "personal_lifetime", "business_lifetime", "enterprise_lifetime"], required=True)
    i.add_argument("--days", type=int, default=30)
    args = ap.parse_args()

    if args.cmd == "genkey":
        key = genkey(args.bits)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({k: str(v) for k, v in key.items()}, fh, indent=2)
        print(f"private key written to {args.out} (keep it out of the repo)")
        print(f"PUBLIC_KEY_N = {key['n']}")
        print(f"PUBLIC_KEY_E = {key['e']}")
        return 0
    with open(args.key, encoding="utf-8") as fh:
        raw = json.load(fh)
    key = {k: int(v) for k, v in raw.items()}
    print(issue(key, args.type, args.days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
