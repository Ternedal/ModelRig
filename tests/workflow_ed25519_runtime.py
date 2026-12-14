"""The Ed25519 implementation DevControl trusts, checked at RUNTIME (#2560 review, non-blocking).

tests/workflow_test_coverage.py pins the reviewed cryptography version as TEXT in
worker/requirements.txt and devcontrol/pyproject.toml. Text can say one thing while
the environment loads another, and an unchanged Python/Rust wrapper does not prove
unchanged behaviour when the OpenSSL underneath moves. This checks what is actually
loaded, and that it behaves:

- the imported cryptography is exactly the pinned version, in both pin sites;
- the OpenSSL it is built on is reported (and is OpenSSL, not another provider);
- RFC 8032 section 7.1 vectors 1 and 2: the key derives the published public key,
  signs to the published signature, and the signature verifies;
- negatives that must never verify: a flipped bit in R, in S, a changed message,
  another public key, and the non-canonical S + L (malleability).

Run: python3 tests/workflow_ed25519_runtime.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAILS = 0


def check(cond: bool, label: str) -> None:
    global FAILS
    print(("  ok   " if cond else "  FAIL ") + label)
    if not cond:
        FAILS += 1


try:
    import cryptography
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.backends.openssl import backend
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
except Exception as exc:  # a missing library is a failure, never a skip
    print(f"FAIL: cryptography unavailable ({type(exc).__name__}: {exc})")
    sys.exit(1)

req = re.findall(r"^cryptography==([0-9.]+)\s*$", (ROOT / "worker/requirements.txt").read_text(), re.M)
pyproject = re.findall(r'"cryptography==([0-9.]+)"', (ROOT / "devcontrol/pyproject.toml").read_text())
check(len(req) == 1 and pyproject == req, f"one pinned version in both sites ({req}, {pyproject})")
check(bool(req) and cryptography.__version__ == req[0],
      f"the LOADED cryptography is the pinned one ({cryptography.__version__} vs {req})")
ossl = backend.openssl_version_text()
print(f"  info OpenSSL under the reviewed Ed25519: {ossl}")
check(ossl.startswith("OpenSSL "), f"the backend is OpenSSL ({ossl})")

# RFC 8032, section 7.1, TEST 1 and TEST 2 (secret key, public key, message, signature).
VECTORS = [
    ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
     "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
    ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
     "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
]
L = 2 ** 252 + 27742317777372353535851937790883648493  # the group order


def verifies(public: bytes, signature: bytes, message: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(signature, message)
        return True
    except InvalidSignature:
        return False


for n, (sk, pk, msg, sig) in enumerate(VECTORS, 1):
    sk_b, pk_b, msg_b, sig_b = (bytes.fromhex(x) for x in (sk, pk, msg, sig))
    key = Ed25519PrivateKey.from_private_bytes(sk_b)
    derived = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    check(derived == pk_b, f"RFC 8032 TEST {n}: the secret key derives the published public key")
    check(key.sign(msg_b) == sig_b, f"RFC 8032 TEST {n}: signing gives the published signature")
    check(verifies(pk_b, sig_b, msg_b), f"RFC 8032 TEST {n}: the published signature verifies")
    s = int.from_bytes(sig_b[32:], "little")
    negatives = {
        "a flipped bit in R": bytes([sig_b[0] ^ 1]) + sig_b[1:],
        "a flipped bit in S": sig_b[:40] + bytes([sig_b[40] ^ 1]) + sig_b[41:],
        "the non-canonical S + L": sig_b[:32] + (s + L).to_bytes(32, "little"),
    }
    for label, bad in negatives.items():
        check(not verifies(pk_b, bad, msg_b), f"RFC 8032 TEST {n}: {label} is refused")
    check(not verifies(pk_b, sig_b, msg_b + b"x"), f"RFC 8032 TEST {n}: a changed message is refused")
    other = bytes.fromhex(VECTORS[n % len(VECTORS)][1])
    check(not verifies(other, sig_b, msg_b), f"RFC 8032 TEST {n}: another public key is refused")

print(f"\n===== ED25519 RUNTIME: {'FAILED ' + str(FAILS) if FAILS else 'all passed'} =====")
sys.exit(1 if FAILS else 0)
