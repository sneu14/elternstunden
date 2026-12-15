# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Software-Authenticator für Tests: erzeugt echte WebAuthn-Antworten (ES256, Attestation "none")."""
import hashlib
import json
import os
import struct

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url


class SoftAuthenticator:
    def __init__(self, origin, rp_id):
        self.origin, self.rp_id = origin, rp_id
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(32)
        self.counter = 0

    def _client_data(self, typ, challenge, origin=None):
        return json.dumps({"type": typ, "challenge": challenge, "origin": origin or self.origin,
                           "crossOrigin": False}).encode()

    def _rp_hash(self, rp_id=None):
        return hashlib.sha256((rp_id or self.rp_id).encode()).digest()

    def create(self, options, origin=None, rp_id=None, uv=True):
        """Antwort auf navigator.credentials.create() (options wie vom Server als JSON geliefert)."""
        nums = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")})
        flags = 0x01 | 0x40 | (0x04 if uv else 0)                         # UP, AT, ggf. UV
        auth = (self._rp_hash(rp_id) + bytes([flags]) + struct.pack(">I", self.counter) + bytes(16)
                + struct.pack(">H", len(self.cred_id)) + self.cred_id + cose)
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
        cd = self._client_data("webauthn.create", options["challenge"], origin)
        return {"id": bytes_to_base64url(self.cred_id), "rawId": bytes_to_base64url(self.cred_id), "type": "public-key",
                "clientExtensionResults": {},
                "response": {"clientDataJSON": bytes_to_base64url(cd), "attestationObject": bytes_to_base64url(att),
                             "transports": ["internal"]}}

    def get(self, options, origin=None, uv=True, cred_id=None):
        """Antwort auf navigator.credentials.get()."""
        self.counter += 1
        auth = self._rp_hash() + bytes([0x01 | (0x04 if uv else 0)]) + struct.pack(">I", self.counter)
        cd = self._client_data("webauthn.get", options["challenge"], origin)
        sig = self.key.sign(auth + hashlib.sha256(cd).digest(), ec.ECDSA(hashes.SHA256()))
        cid = cred_id or self.cred_id
        return {"id": bytes_to_base64url(cid), "rawId": bytes_to_base64url(cid), "type": "public-key",
                "clientExtensionResults": {},
                "response": {"clientDataJSON": bytes_to_base64url(cd), "authenticatorData": bytes_to_base64url(auth),
                             "signature": bytes_to_base64url(sig), "userHandle": None}}


__all__ = ["SoftAuthenticator", "base64url_to_bytes"]
