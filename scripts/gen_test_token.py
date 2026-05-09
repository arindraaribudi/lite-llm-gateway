#!/usr/bin/env python3
"""
Generate a test JWT and serve a local JWKS endpoint for manual web UI testing.

Usage:
    python scripts/gen_test_token.py

Then update .env:
    OIDC_ISSUER=http://localhost:9999
    OIDC_AUDIENCE=test-gateway

Copy the printed token into the web UI's Bearer token field.
"""
import base64
import json
import sys
import time
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

try:
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives import serialization
    from jose import jwt
except ImportError:
    sys.exit(
        "Missing dependencies. Run:\n"
        "  pip install python-jose[cryptography] cryptography"
    )

ISSUER = "http://host.docker.internal:9999"
AUDIENCE = "test-gateway"
KID = "local-test-key-1"
PORT = 9999


# ── Key generation ────────────────────────────────────────────────────────────

private_key = rsa.generate_private_key(
    public_exponent=65537, key_size=2048, backend=default_backend()
)
public_key = private_key.public_key()


def _b64url(n: int) -> str:
    length = (n.bit_length() + 7) // 8
    return base64.urlsafe_b64encode(n.to_bytes(length, "big")).rstrip(b"=").decode()


nums = public_key.public_numbers()
JWKS = {
    "keys": [
        {
            "kty": "RSA",
            "kid": KID,
            "use": "sig",
            "alg": "RS256",
            "n": _b64url(nums.n),
            "e": _b64url(nums.e),
        }
    ]
}


# ── JWT generation ─────────────────────────────────────────────────────────────

def make_token(sub: str = "test-user", rate_limit_rpm: int = 60, ttl: int = 3600) -> str:
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    payload = {
        "sub": sub,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "exp": int(time.time()) + ttl,
        "iat": int(time.time()),
        "rate_limit_rpm": rate_limit_rpm,
    }
    return jwt.encode(payload, pem, algorithm="RS256", headers={"kid": KID})


# ── Local JWKS server ──────────────────────────────────────────────────────────

jwks_bytes = json.dumps(JWKS).encode()


class JWKSHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/.well-known/jwks.json":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(jwks_bytes)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        pass  # suppress access logs


def start_jwks_server():
    server = HTTPServer(("localhost", PORT), JWKSHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


# ── Main ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    token = make_token()
    server = start_jwks_server()

    print("\n=== Test JWT Token ===")
    print(token)
    print()
    print("=== Setup Instructions ===")
    print(f"1. Add/update these lines in your .env:")
    print(f"   OIDC_ISSUER={ISSUER}")
    print(f"   OIDC_AUDIENCE={AUDIENCE}")
    print()
    print(f"2. JWKS server is running at: {ISSUER}/.well-known/jwks.json")
    print(f"   (keep this script running while you test)")
    print()
    print(f"3. In the web UI, use the token above as your Bearer token.")
    print(f"   Token expires in 1 hour.")
    print()
    print("Press Ctrl+C to stop the JWKS server.")

    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()
        print("\nStopped.")
