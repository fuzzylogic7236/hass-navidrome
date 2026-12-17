"""Read a public trust anchor through Home Assistant's temporary upload store."""

import re
from datetime import UTC, datetime

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.serialization import Encoding
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.core import HomeAssistant

MAX_CERT_BYTES = 64 * 1024
_PEM = re.compile(
    rb"-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----"
)


class CertificateError(Exception):
    """A safe translation key for the upload field."""


def read_uploaded_ca(hass: HomeAssistant, file_id: str) -> str:
    """Consume one upload in the executor. Only canonical public PEM may persist."""
    try:
        with process_uploaded_file(hass, file_id) as path, path.open("rb") as stream:
            raw = stream.read(MAX_CERT_BYTES + 1)
    except (ValueError, OSError, KeyError) as exc:
        raise CertificateError("upload_missing") from exc

    if not raw or len(raw) > MAX_CERT_BYTES:
        raise CertificateError("invalid_ca")
    try:
        if raw.startswith(b"\x30"):
            cert = x509.load_der_x509_certificate(raw)
            if cert.public_bytes(Encoding.DER) != raw:
                raise CertificateError("invalid_ca")
        else:
            pem = raw.removeprefix(b"\xef\xbb\xbf").strip()
            if not _PEM.fullmatch(pem):
                raise CertificateError("invalid_ca")
            cert = x509.load_pem_x509_certificate(pem)
        constraints = cert.extensions.get_extension_for_class(x509.BasicConstraints)
        if not constraints.value.ca:
            raise CertificateError("not_ca")
        now = datetime.now(UTC)
        if not cert.not_valid_before_utc <= now <= cert.not_valid_after_utc:
            raise CertificateError("ca_date")
        return cert.public_bytes(Encoding.PEM).decode("ascii")
    except x509.ExtensionNotFound as exc:
        raise CertificateError("not_ca") from exc
    except (
        ValueError,
        UnsupportedAlgorithm,
        x509.DuplicateExtension,
        x509.UnsupportedGeneralNameType,
    ) as exc:
        raise CertificateError("invalid_ca") from exc
