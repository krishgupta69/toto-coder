"""Encryption between devices: TLS with a certificate the coordinator makes for itself.

There is no certificate authority on a home network, so a worker remembers the exact certificate it
paired with and accepts no other. Before pairing it can't know which certificate is right, so both
screens show a short fingerprint of it for the person to compare, as SSH does.

Making a certificate needs the `cryptography` package, which only the coordinator has to have. A
worker checks it with Python's own `ssl`, so a phone doesn't need anything extra.
"""

import hashlib
import ssl
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from toto.net.pairing import write_private

IDENTITY = "identity.pem"  # the private key and the certificate, in a file only this user can read
LOOK_TIMEOUT_S = 5
# Far apart on purpose: a device whose clock is wrong should still be able to connect. The pinned
# certificate is what's trusted, not its dates.
VALID_FROM = datetime(2020, 1, 1, tzinfo=UTC)
VALID_TO = datetime(2049, 12, 31, tzinfo=UTC)
_BEGIN = "-----BEGIN CERTIFICATE-----"


class TlsError(Exception):
    """No secure connection is possible. The message is written for the user."""


def own_certificate(folder: Path) -> tuple[Path, str]:
    """The coordinator's identity file and its certificate, made the first time it's needed."""
    path = folder / IDENTITY
    if not path.exists():
        write_private(path, _new_identity())
    text = path.read_text(encoding="ascii")
    return path, text[text.index(_BEGIN) :]


def _new_identity() -> str:
    try:
        from cryptography import x509  # noqa: PLC0415 - only the coordinator needs it
        from cryptography.hazmat.primitives import hashes, serialization  # noqa: PLC0415
        from cryptography.hazmat.primitives.asymmetric import ec  # noqa: PLC0415
        from cryptography.x509.oid import NameOID  # noqa: PLC0415
    except ImportError as error:
        raise TlsError(
            "This device can't be the coordinator: it needs the 'cryptography' package to encrypt "
            "the connection. Install it with pip, or on Termux with: pkg install "
            "python-cryptography"
        ) from error
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TOTO coordinator")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(VALID_FROM)
        .not_valid_after(VALID_TO)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return (private + certificate.public_bytes(serialization.Encoding.PEM)).decode("ascii")


def fingerprint(certificate: str) -> str:
    """The first 80 bits of the certificate's SHA-256, in groups that are easy to compare.

    Making another certificate that starts the same would take about 2^80 tries.
    """
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate)).hexdigest()[:20].upper()
    return " ".join(digest[i : i + 4] for i in range(0, len(digest), 4))


def server_certificate(url: str) -> str:
    """The certificate a coordinator shows. Nothing vouches for it: a person has to compare it."""
    parts = urlsplit(url)
    if not parts.hostname:
        raise TlsError(f"'{url}' isn't an address like https://192.168.1.5:47821.")
    try:
        address = (parts.hostname, parts.port or 443)
        return ssl.get_server_certificate(address, timeout=LOOK_TIMEOUT_S)
    except (OSError, ValueError) as error:  # ssl.SSLError is an OSError
        raise TlsError(f"Can't connect to the coordinator at {url}: {error}") from error


def trust_only(certificate: str) -> ssl.SSLContext:
    """Connect only to whoever has the private key of this exact certificate."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False  # home addresses change; the certificate says who it is
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=certificate)
    return context


def is_wrong_certificate(error: BaseException | None) -> bool:
    """Whether a failed connection failed because someone else answered."""
    while error is not None:
        if isinstance(error, ssl.SSLCertVerificationError):
            return True
        error = error.__cause__ or error.__context__
    return False


def coordinator_url(address: str) -> str:
    """The https address for what someone typed: '192.168.1.5:47821' and 'http://...' work too."""
    address = address.strip().rstrip("/")
    return "https://" + address.split("://", 1)[-1]
