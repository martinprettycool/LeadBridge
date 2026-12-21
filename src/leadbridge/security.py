import hmac
from time import time

def verify_signature(payload: bytes, secret: bytes, received_signature: str) -> bool:
    if len(received_signature) != 64 or not received_signature.isascii():
        return False
    expected_signature = hmac.new(secret, payload, "sha256").hexdigest()
    return hmac.compare_digest(expected_signature, received_signature)

def verify_webhook(payload: bytes, secret: bytes, received_signature: str, timestamp: int, now: int, tolerance_seconds: int = 300) -> bool:

    difference = abs(now - timestamp)

    if difference > tolerance_seconds:
        return False

    signed_payload = str(timestamp).encode("ascii") + b"." + payload

    return verify_signature(signed_payload, secret, received_signature)