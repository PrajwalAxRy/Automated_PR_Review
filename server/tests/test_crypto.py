import time

from utils.crypto import decrypt, encrypt

SECRET = "a-secret"


def test_roundtrip():
    assert decrypt(encrypt("gho_token", SECRET), SECRET) == "gho_token"


def test_ciphertext_does_not_leak_plaintext():
    assert "gho_token" not in encrypt("gho_token", SECRET)


def test_wrong_secret_returns_none():
    assert decrypt(encrypt("gho_token", SECRET), "other-secret") is None


def test_tampered_payload_returns_none():
    payload = encrypt("gho_token", SECRET)
    tampered = payload[:-4] + ("aaaa" if not payload.endswith("aaaa") else "bbbb")
    assert decrypt(tampered, SECRET) is None


def test_garbage_payload_returns_none():
    assert decrypt("not-a-fernet-token", SECRET) is None


def test_expired_payload_returns_none():
    payload = encrypt("gho_token", SECRET)
    time.sleep(1.1)  # Fernet timestamps have 1-second resolution
    assert decrypt(payload, SECRET, max_age=0) is None
