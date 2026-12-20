"""Signed requests and replies: a device proves it holds its key without ever sending it.

Pairing gives the coordinator and the device one shared random key. After that, every request
carries an HMAC of what it asks for: the method, the path, the time, a random nonce and a hash of
the body. Every reply carries an HMAC of the request's signature, the status and the reply's body.

So someone recording the Wi-Fi sees signatures but never the key. They can't change a request or a
reply without it showing, and can't send an old request again. A fake coordinator can't produce a
valid reply, so a worker only ever takes jobs from the coordinator it paired with. This is the same
idea as AWS request signing, built from Python's own `hmac` and `secrets`.
"""

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass, field

SCHEME = "Toto"
MAX_CLOCK_DIFFERENCE_S = 60
SIGNATURE_HEADER = "X-Toto-Signature"
TIME_HEADER = "X-Toto-Time"


class AuthError(Exception):
    """A request or reply isn't signed by the key it claims."""


@dataclass(frozen=True)
class Claim:
    """Who a request says it comes from, and its signature."""

    device: str
    at: int
    nonce: str
    signature: str


def new_key() -> str:
    """32 random bytes as hex: far too many to guess."""
    return secrets.token_hex(32)


def body_hash(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def request_signature(
    key: str, method: str, path: str, device: str, at: int, nonce: str, body: bytes
) -> str:
    message = "\n".join((method.upper(), path, device, str(at), nonce, body_hash(body)))
    return _hmac(key, message)


def reply_signature(key: str, request_sig: str, status: int, at: str, body: bytes) -> str:
    """Signs a reply to one request, with the coordinator's clock, so neither can be faked."""
    return _hmac(key, "\n".join((request_sig, str(status), at, body_hash(body))))


def sign_request(
    key: str, device: str, method: str, path: str, body: bytes, at: int | None = None
) -> tuple[str, str]:
    """Returns the Authorization header for a request and its signature."""
    at = int(time.time()) if at is None else at
    nonce = secrets.token_hex(16)
    signature = request_signature(key, method, path, device, at, nonce, body)
    return f"{SCHEME} {device}:{at}:{nonce}:{signature}", signature


def read_claim(header: str | None) -> Claim:
    """Read an Authorization header. Raises AuthError if it isn't ours."""
    scheme, _, value = (header or "").partition(" ")
    parts = value.split(":")
    if scheme != SCHEME or len(parts) != 4:
        raise AuthError("This request isn't signed.")
    device, at, nonce, signature = parts
    if not at.isdigit() or len(nonce) != 32 or len(signature) != 64:
        raise AuthError("This request's signature is malformed.")
    return Claim(device, int(at), nonce, signature)


def check_request(key: str, claim: Claim, method: str, path: str, body: bytes) -> None:
    """Raise AuthError unless `claim` was made with `key` for exactly this request."""
    expected = request_signature(key, method, path, claim.device, claim.at, claim.nonce, body)
    if not hmac.compare_digest(expected, claim.signature):
        raise AuthError("The signature is wrong.")


def check_reply(
    key: str, request_sig: str, status: int, at: str, body: bytes, signature: str
) -> None:
    expected = reply_signature(key, request_sig, status, at, body)
    if not hmac.compare_digest(expected, signature or ""):
        raise AuthError("The reply isn't signed by the coordinator this device paired with.")


@dataclass
class NonceBook:
    """Remembers recent nonces, so a recorded request can't be sent a second time.

    A request older than MAX_CLOCK_DIFFERENCE_S is refused anyway, so a nonce only has to be kept
    that long (twice that, to allow for clocks running either way).
    """

    seen: dict[tuple[str, str], float] = field(default_factory=dict)

    def check(self, claim: Claim, now: float) -> None:
        if abs(now - claim.at) > MAX_CLOCK_DIFFERENCE_S:
            raise AuthError(
                f"This device's clock is {now - claim.at:+.0f} s off from the coordinator's."
            )
        self._forget_old(now)
        if (claim.device, claim.nonce) in self.seen:
            raise AuthError("This request was already used.")
        self.seen[claim.device, claim.nonce] = now

    def _forget_old(self, now: float) -> None:
        limit = now - 2 * MAX_CLOCK_DIFFERENCE_S
        for key in [key for key, at in self.seen.items() if at < limit]:
            del self.seen[key]


def _hmac(key: str, message: str) -> str:
    return hmac.new(bytes.fromhex(key), message.encode(), hashlib.sha256).hexdigest()
