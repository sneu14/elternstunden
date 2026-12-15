# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Passkeys im Admin: einrichten und entfernen (Mein Konto) sowie Anmeldung ohne Passwort."""
from flask import current_app, flash, g, jsonify, redirect, request, url_for

from .admin import _start_session, bp, login_target, staff_required
from .models import AdminPasskey, db
from .passkeys import PasskeyError, authenticate, authentication_options, register, registration_options
from .security import client_ip, is_limited, minutes, record
from .settings import runtime

PW_FAILS, PW_WINDOW = 5, 15 * 60


def _error(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


# ---------------------------------------------------------------- Einrichten (eigenes Konto)

@bp.post("/passkeys/optionen")
@staff_required
def passkey_register_options():
    """Schritt 1: eigenes Passwort bestätigen, dann Optionen für navigator.credentials.create()."""
    key = f"passkey-pw:{g.admin.id}"
    wait = is_limited(key, PW_FAILS, PW_WINDOW)
    if wait:
        return _error(f"Zu viele falsche Passwörter – bitte in {minutes(wait)} erneut versuchen.", 429)
    if not g.admin.check_password((request.form.get("password") or "")[:1024]):
        record(key)
        current_app.logger.warning("Passkey einrichten: falsches Passwort von %s (IP %s)", g.admin.username, client_ip())
        return _error("Passwort falsch.", 403)
    if len(g.admin.passkeys) >= 20:
        return _error("Höchstens 20 Passkeys pro Benutzer.")
    name = " ".join((request.form.get("name") or "").split())[:80] or "Passkey"
    return jsonify({"ok": True, "options": registration_options(g.admin, name)})


@bp.post("/passkeys/neu")
@staff_required
def passkey_register():
    """Schritt 2: Antwort des Browsers prüfen und speichern."""
    data = request.get_json(silent=True) or {}
    try:
        pk = register(g.admin, data.get("credential") or {})
    except PasskeyError as e:
        return _error(str(e))
    current_app.logger.info("Passkey „%s“ eingerichtet für %s (IP %s)", pk.name, g.admin.username, client_ip())
    flash(f"Passkey „{pk.name}“ eingerichtet. Sie können sich damit ab sofort ohne Passwort anmelden.", "ok")
    return jsonify({"ok": True, "redirect": url_for("admin.account") + "#passkeys"})


@bp.post("/passkeys/<int:pid>/loeschen")
@staff_required
def passkey_delete(pid):
    pk = AdminPasskey.query.filter_by(id=pid, user_id=g.admin.id).first_or_404()
    db.session.delete(pk)
    db.session.commit()
    current_app.logger.info("Passkey „%s“ entfernt von %s", pk.name, g.admin.username)
    flash(f"Passkey „{pk.name}“ entfernt.", "ok")
    return redirect(url_for("admin.account") + "#passkeys")


# ---------------------------------------------------------------- Anmeldung mit Passkey

def _login_blocked():
    return is_limited(f"login-ip:{client_ip()}", runtime("LOGIN_FAILS_PER_IP"), 15 * 60)


@bp.post("/login/passkey/optionen")
def passkey_login_options():
    wait = _login_blocked()
    if wait:
        return _error(f"Zu viele fehlgeschlagene Anmeldeversuche. Bitte in {minutes(wait)} erneut versuchen.", 429)
    return jsonify({"ok": True, "options": authentication_options()})


@bp.post("/login/passkey")
def passkey_login():
    wait = _login_blocked()
    if wait:
        return _error(f"Zu viele fehlgeschlagene Anmeldeversuche. Bitte in {minutes(wait)} erneut versuchen.", 429)
    data = request.get_json(silent=True) or {}
    try:
        u = authenticate(data.get("credential") or {})
    except PasskeyError as e:
        record(f"login-ip:{client_ip()}")
        current_app.logger.warning("Passkey-Anmeldung fehlgeschlagen (IP %s): %s", client_ip(), e)
        return _error(str(e), 403)
    _start_session(u)
    current_app.logger.info("Admin-Login per Passkey: %s (IP %s)", u.username, client_ip())
    return jsonify({"ok": True, "redirect": login_target(u, data.get("next"))})
