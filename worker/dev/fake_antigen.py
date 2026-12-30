#!/usr/bin/env python3
"""Local loopback Antigen OIDC fake for T05 admission comparisons.

Implements discovery, JWKS, authorize (PKCE S256), token and userinfo.
No network beyond 127.0.0.1.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def int_to_b64u(n: int) -> str:
    return b64u(n.to_bytes((n.bit_length() + 7) // 8, "big"))


class FakeAntigen:
    def sign_payload(self, payload: dict) -> str:
        header = {"alg": "RS256", "kid": self.kid, "typ": "JWT"}
        signing_input = b64u(json.dumps(header, separators=(",", ":")).encode()) + "." + b64u(json.dumps(payload, separators=(",", ":")).encode())
        sig = self.private_key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
        return signing_input + "." + b64u(sig)

    def __init__(self, fixed_epoch: int, client_id: str = "vtodo-test-client", client_secret: str = "vtodo-test-secret"):
        self.fixed_epoch = fixed_epoch
        self.client_id = client_id
        self.client_secret = client_secret
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_numbers = self.private_key.public_key().public_numbers()
        self.kid = "fake-antigen-key-1"
        self.identity = {}
        self.codes = {}
        self.tokens = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, status, obj):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                if u.path == "/.well-known/openid-configuration":
                    self._json(200, {
                        "issuer": outer.issuer,
                        "authorization_endpoint": outer.url + "/authorize",
                        "token_endpoint": outer.url + "/token",
                        "userinfo_endpoint": outer.url + "/userinfo",
                        "jwks_uri": outer.url + "/jwks",
                    })
                    return
                if u.path == "/jwks":
                    self._json(200, {"keys": [{
                        "kty": "RSA", "use": "sig", "alg": "RS256", "kid": outer.kid,
                        "n": int_to_b64u(outer.public_numbers.n),
                        "e": int_to_b64u(outer.public_numbers.e),
                    }]})
                    return
                if u.path == "/authorize":
                    q = urllib.parse.parse_qs(u.query)
                    redirect_uri = (q.get("redirect_uri") or [""])[0]
                    state = (q.get("state") or [""])[0]
                    nonce = (q.get("nonce") or [""])[0]
                    challenge = (q.get("code_challenge") or [""])[0]
                    if (q.get("client_id") or [""])[0] != outer.client_id or not redirect_uri or not challenge or (q.get("code_challenge_method") or [""])[0] != "S256":
                        self._json(400, {"error": "invalid_request"})
                        return
                    code = secrets.token_urlsafe(24)
                    outer.codes[code] = {
                        "redirect_uri": redirect_uri, "challenge": challenge,
                        "nonce": nonce, "identity": dict(outer.identity),
                    }
                    loc = redirect_uri + "?" + urllib.parse.urlencode({"code": code, "state": state})
                    self.send_response(302)
                    self.send_header("location", loc)
                    self.send_header("content-length", "0")
                    self.end_headers()
                    return
                if u.path == "/userinfo":
                    auth = self.headers.get("authorization", "")
                    tok = auth[7:] if auth.lower().startswith("bearer ") else ""
                    info = outer.tokens.get(tok)
                    if info is None:
                        self._json(401, {"error": "invalid_token"})
                        return
                    self._json(200, info)
                    return
                self._json(404, {"error": "not_found"})

            def do_POST(self):
                u = urllib.parse.urlparse(self.path)
                if u.path != "/token":
                    self._json(404, {"error": "not_found"})
                    return
                length = int(self.headers.get("content-length", "0"))
                raw = self.rfile.read(length).decode("utf-8", "replace")
                form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
                code = form.get("code", "")
                rec = outer.codes.get(code)
                if rec is None or form.get("client_id") != outer.client_id or form.get("client_secret") != outer.client_secret or form.get("redirect_uri") != rec["redirect_uri"]:
                    self._json(400, {"error": "invalid_grant"})
                    return
                verifier = form.get("code_verifier", "")
                want = b64u(hashlib.sha256(verifier.encode()).digest())
                if want != rec["challenge"]:
                    self._json(400, {"error": "invalid_grant"})
                    return
                outer.codes.pop(code, None)
                ident = rec["identity"]
                payload = {
                    "iss": outer.issuer, "aud": outer.client_id, "iat": outer.fixed_epoch, "exp": outer.fixed_epoch + 600,
                    "nonce": rec["nonce"],
                }
                payload.update(ident)
                id_token = outer.sign_payload(payload)
                access = secrets.token_urlsafe(32)
                info = dict(ident)
                info["sub"] = info.get("sub", "")
                outer.tokens[access] = info
                self._json(200, {"access_token": access, "token_type": "Bearer", "id_token": id_token, "expires_in": 600})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.issuer = self.url
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
