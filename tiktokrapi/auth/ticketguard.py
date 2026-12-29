"""TikTok TicketGuard (ZTCA) ECDSA P-256 request signer.

Derived from TikTok's web login bundle (`1484.d3fee3e1.js` / `2014.e4ab48e6.js`):
  - Keypair: ECDSA on NIST P-256 (secp256r1)
  - Public key header (`tt-ticket-guard-public-key`): base64 of 65-byte uncompressed point
    (0x04 || x(32) || y(32)), matching `exportKey("spki").slice(-65)`
  - Server data header (`tt-ticket-guard-server-data`): base64 JSON containing
    `{"tickets": [{"ticket": "...", "ts_sign": "..."}]}`
  - Preimage: `ticket={ticket}&path={path}&timestamp={unix_seconds}`
  - Signature (`req_sign`): base64 of ASN.1 DER ECDSA-SHA256 signature
  - Client data header (`tt-ticket-guard-client-data`): base64 JSON of
    `{"ts_sign", "req_content": "ticket,path,timestamp", "req_sign", "timestamp"}`
"""
from __future__ import annotations

import base64
import json
import time
from collections.abc import Mapping

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class TicketGuard:
    """Stateful ECDSA P-256 TicketGuard signer for TikTok passport/web requests."""

    def __init__(
        self,
        *,
        private_key_pem: str | None = None,
        ticket: str = "",
        ts_sign: str = "",
    ):
        if private_key_pem:
            key = serialization.load_pem_private_key(
                private_key_pem.encode("utf-8"), password=None
            )
            if not isinstance(key, ec.EllipticCurvePrivateKey):
                raise ValueError("TicketGuard key must be an EC private key")
            self._private_key = key
        else:
            self._private_key = ec.generate_private_key(ec.SECP256R1())
        self.ticket = ticket
        self.ts_sign = ts_sign

    @property
    def private_key_pem(self) -> str:
        return self._private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")

    @property
    def public_key_b64(self) -> str:
        """Base64-encoded 65-byte uncompressed EC P-256 public point."""
        raw = self._private_key.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        return base64.b64encode(raw).decode("ascii")

    @property
    def has_ticket(self) -> bool:
        return bool(self.ticket and self.ts_sign)

    def sign_der_b64(self, message: str) -> str:
        """Sign UTF-8 message with ECDSA-SHA256, returning base64 ASN.1 DER signature."""
        sig_der = self._private_key.sign(
            message.encode("utf-8"),
            ec.ECDSA(hashes.SHA256()),
        )
        return base64.b64encode(sig_der).decode("ascii")

    def verify_der_b64(self, message: str, sig_b64: str) -> bool:
        """Verify a base64 ASN.1 DER signature against this keypair's public key."""
        try:
            self._private_key.public_key().verify(
                base64.b64decode(sig_b64),
                message.encode("utf-8"),
                ec.ECDSA(hashes.SHA256()),
            )
            return True
        except Exception:
            return False

    def ingest_response_headers(self, headers: Mapping[str, str | None]) -> bool:
        """Parse `tt-ticket-guard-server-data` from HTTP response headers.
        Returns True if ticket/ts_sign were updated."""
        raw_val = None
        for k, v in headers.items():
            if k.lower() == "tt-ticket-guard-server-data" and v:
                raw_val = v
                break
        if not raw_val:
            return False
        try:
            padded = raw_val + "=" * (-len(raw_val) % 4)
            decoded = base64.b64decode(padded).decode("utf-8")
            parsed = json.loads(decoded)
            tickets = parsed.get("tickets")
            if isinstance(tickets, list) and tickets and isinstance(tickets[0], dict):
                entry = tickets[0]
                ticket = str(entry.get("ticket") or "")
                ts_sign = str(entry.get("ts_sign") or "")
                if ticket:
                    self.ticket = ticket
                    if ts_sign:
                        self.ts_sign = ts_sign
                    return True
        except Exception:
            return False
        return False

    def build_client_data(
        self,
        path: str,
        *,
        timestamp: int | None = None,
    ) -> str:
        """Build base64-encoded `tt-ticket-guard-client-data` payload for `path`."""
        if not self.ticket:
            return ""
        ts = int(time.time()) if timestamp is None else int(timestamp)
        sign_data = f"ticket={self.ticket}&path={path}&timestamp={ts}"
        payload = {
            "ts_sign": self.ts_sign,
            "req_content": "ticket,path,timestamp",
            "req_sign": self.sign_der_b64(sign_data),
            "timestamp": ts,
        }
        return base64.b64encode(
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")

    def sign_headers(
        self,
        path: str,
        *,
        timestamp: int | None = None,
        version: int = 2,
        iteration_version: int = 0,
    ) -> dict[str, str]:
        """Return `tt-ticket-guard-*` HTTP headers for a request to `path`."""
        headers = {
            "tt-ticket-guard-public-key": self.public_key_b64,
            "tt-ticket-guard-web-version": "1",
            "tt-ticket-guard-version": str(version),
            "tt-ticket-guard-iteration-version": str(iteration_version),
        }
        if self.ticket:
            client_data = self.build_client_data(path, timestamp=timestamp)
            if client_data:
                headers["tt-ticket-guard-client-data"] = client_data
        return headers

    def client_data_cookie(self, scene: str = "login") -> str:
        """Build base64 JSON value for the `tt_ticket_guard_client_data` cookie."""
        payload = {
            "tt-ticket-guard-version": 2,
            "tt-ticket-guard-iteration-version": 1,
            "tt-ticket-guard-scene": scene,
            "tt-ticket-guard-public-key": self.public_key_b64,
            "tt-ticket-guard-web-version": 1,
        }
        return base64.b64encode(
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
