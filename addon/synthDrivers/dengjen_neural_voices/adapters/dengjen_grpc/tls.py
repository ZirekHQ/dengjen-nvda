"""TLS to the helper, which generates a certificate per launch and prints it."""

import base64
import re
import ssl
from pathlib import Path

EPHEMERAL_ENVIRONMENT_VARIABLE = "DENGJEN_GRPC_TLS_EPHEMERAL"
# The helper refuses to start when either is set together with the variable above.
CERTIFICATE_FILE_ENVIRONMENT_VARIABLES = (
    "DENGJEN_GRPC_TLS_CERT",
    "DENGJEN_GRPC_TLS_KEY",
)
_CERTIFICATE_LINE_RE = re.compile(
    r"DENGJEN_GRPC_TLS_CERT_DER=([A-Za-z0-9+/]+={0,2})\r?\n"
)


def printed_certificate(log_path):
    """Return the PEM certificate the helper printed before its listening port."""
    content = Path(log_path).read_bytes().decode(errors="replace")
    match = _CERTIFICATE_LINE_RE.search(content)
    if match is None:
        raise RuntimeError("dengjen-tts-grpc.exe did not print its TLS certificate")
    der = base64.b64decode(match.group(1), validate=True)
    return ssl.DER_cert_to_PEM_cert(der).encode()
