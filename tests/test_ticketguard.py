"""Unit tests for TicketGuard ECDSA P-256 signer."""
import base64
import json

from tiktokrapi.auth.ticketguard import TicketGuard


def test_public_key_is_65_byte_uncompressed_p256():
    tg = TicketGuard()
    raw = base64.b64decode(tg.public_key_b64)
    assert len(raw) == 65
    assert raw[0] == 0x04


def test_pem_roundtrip_preserves_public_key():
    tg1 = TicketGuard()
    tg2 = TicketGuard(private_key_pem=tg1.private_key_pem)
    assert tg2.public_key_b64 == tg1.public_key_b64


def test_ingest_server_data_and_sign_headers():
    tg = TicketGuard()
    server_payload = {"tickets": [{"ticket": "TKT_123", "ts_sign": "TS_SIGN_ABC"}]}
    server_b64 = base64.b64encode(json.dumps(server_payload).encode()).decode()

    assert tg.ingest_response_headers({"Tt-Ticket-Guard-Server-Data": server_b64}) is True
    assert tg.ticket == "TKT_123"
    assert tg.ts_sign == "TS_SIGN_ABC"

    headers = tg.sign_headers("/passport/web/user/login/", timestamp=1798480000)
    assert headers["tt-ticket-guard-public-key"] == tg.public_key_b64
    assert headers["tt-ticket-guard-web-version"] == "1"
    assert headers["tt-ticket-guard-version"] == "2"
    assert headers["tt-ticket-guard-iteration-version"] == "0"

    client_data = json.loads(base64.b64decode(headers["tt-ticket-guard-client-data"]))
    assert client_data["ts_sign"] == "TS_SIGN_ABC"
    assert client_data["req_content"] == "ticket,path,timestamp"
    assert client_data["timestamp"] == 1798480000

    preimage = "ticket=TKT_123&path=/passport/web/user/login/&timestamp=1798480000"
    assert tg.verify_der_b64(preimage, client_data["req_sign"]) is True
