import hmac

def verify_signature(payload: bytes, secret: bytes, received_signature: str) -> bool:
    if len(received_signature) != 64 or not received_signature.isascii():
        return False
    expected_signature = hmac.new(secret, payload, "sha256").hexdigest()
    return hmac.compare_digest(expected_signature, received_signature)