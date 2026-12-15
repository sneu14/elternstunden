# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Passkeys (WebAuthn) für die Admin-Anmeldung – Prüfung mit der Bibliothek py_webauthn.

Relying Party ist die Domain aus PUBLIC_BASE_URL; ein Passkey gilt also nur für genau diese Adresse.
Verlangt werden auffindbare Schlüssel (Anmeldung ohne Benutzernamen) und Benutzerverifikation (PIN,
Fingerabdruck, Gesicht). Die Challenge liegt in der (signierten) Sitzung und gilt 5 Minuten.
"""
import json
import time
from urllib.parse import urlsplit

from flask import current_app, session
from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                      verify_authentication_response, verify_registration_response)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, AuthenticatorTransport,
                                      PublicKeyCredentialDescriptor, ResidentKeyRequirement,
                                      UserVerificationRequirement)

from .models import AdminPasskey, db, utcnow

RP_NAME = "Elternstunden"
CHALLENGE_TTL = 300


class PasskeyError(ValueError):
    pass


def origin():
    u = urlsplit(current_app.config["PUBLIC_BASE_URL"])
    return f"{u.scheme}://{u.netloc}"


def rp_id():
    return urlsplit(current_app.config["PUBLIC_BASE_URL"]).hostname


def _remember(kind, challenge, **extra):
    session[f"pk_{kind}"] = {"c": bytes_to_base64url(challenge), "t": int(time.time()), **extra}


def _take(kind):
    """Challenge aus der Sitzung holen (nur einmal verwendbar)."""
    data = session.pop(f"pk_{kind}", None)
    if not data or time.time() - data.get("t", 0) > CHALLENGE_TTL:
        raise PasskeyError("Die Anfrage ist abgelaufen – bitte noch einmal versuchen.")
    return base64url_to_bytes(data["c"]), data


def _transports(pk):
    out = []
    for t in (pk.transports or "").split(","):
        try:
            out.append(AuthenticatorTransport(t))
        except ValueError:
            pass
    return out or None


def registration_options(user, name):
    opts = generate_registration_options(
        rp_id=rp_id(), rp_name=RP_NAME, user_id=f"elternstunden-admin-{user.id}".encode(),
        user_name=user.username, user_display_name=user.username,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=pk.credential_id, transports=_transports(pk))
                             for pk in user.passkeys])
    _remember("reg", opts.challenge, uid=user.id, name=name)
    return json.loads(options_to_json(opts))


def register(user, credential):
    """Antwort des Browsers prüfen und den Passkey speichern."""
    challenge, data = _take("reg")
    if data.get("uid") != user.id:
        raise PasskeyError("Die Anfrage gehört zu einem anderen Benutzer.")
    try:
        v = verify_registration_response(credential=credential, expected_challenge=challenge,
                                         expected_origin=origin(), expected_rp_id=rp_id(),
                                         require_user_verification=True)
    except Exception as e:  # noqa: BLE001 – py_webauthn meldet Prüffehler mit verschiedenen Ausnahmen
        current_app.logger.warning("Passkey-Registrierung abgelehnt (%s): %s", user.username, e)
        raise PasskeyError("Der Passkey konnte nicht geprüft werden.") from None
    if AdminPasskey.query.filter_by(credential_id=v.credential_id).first():
        raise PasskeyError("Dieser Passkey ist bereits eingerichtet.")
    transports = (credential.get("response", {}) or {}).get("transports") if isinstance(credential, dict) else None
    pk = AdminPasskey(user_id=user.id, credential_id=v.credential_id, public_key=v.credential_public_key,
                      sign_count=v.sign_count, name=data.get("name") or "Passkey",
                      transports=",".join(t for t in (transports or []) if isinstance(t, str))[:200] or None)
    db.session.add(pk)
    db.session.commit()
    return pk


def authentication_options():
    opts = generate_authentication_options(rp_id=rp_id(), user_verification=UserVerificationRequirement.REQUIRED)
    _remember("auth", opts.challenge)
    return json.loads(options_to_json(opts))


def authenticate(credential):
    """Anmeldung prüfen. Gibt den Benutzer zurück oder wirft PasskeyError."""
    challenge, _data = _take("auth")
    try:
        raw_id = base64url_to_bytes(credential["rawId"])
    except Exception:  # noqa: BLE001
        raise PasskeyError("Ungültige Antwort des Browsers.") from None
    pk = AdminPasskey.query.filter_by(credential_id=raw_id).first()
    if not pk:
        raise PasskeyError("Dieser Passkey ist hier nicht (mehr) eingerichtet.")
    try:
        v = verify_authentication_response(credential=credential, expected_challenge=challenge,
                                           expected_rp_id=rp_id(), expected_origin=origin(),
                                           credential_public_key=pk.public_key,
                                           credential_current_sign_count=pk.sign_count,
                                           require_user_verification=True)
    except Exception as e:  # noqa: BLE001
        current_app.logger.warning("Passkey-Anmeldung abgelehnt (%s): %s", pk.user.username, e)
        raise PasskeyError("Der Passkey konnte nicht geprüft werden.") from None
    pk.sign_count = v.new_sign_count
    pk.last_used_at = utcnow()
    db.session.commit()
    return pk.user
