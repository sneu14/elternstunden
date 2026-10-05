# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Info-Dashboard: Stand der Kita als Webseite (gleiche Inhalte wie der PDF-Aushang).
Zugang über einen geheimen, im Admin neu setzbaren Link – ohne Angaben zu einzelnen Familien."""
import hmac
import re

from flask import Blueprint, current_app, jsonify, render_template

from .models import the_kita
from .qr import qr_svg
from .security import client_ip, is_limited, minutes, record
from .settings import dashboard_config

bp = Blueprint("board", __name__)
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
_VERSION = None


def page_version():
    """Kennung der ausgelieferten Dashboard-Seite (Template, Styles, Berechnung). Ändert sie sich nach einem
    Update, lädt eine offene Anzeige sich einmal komplett neu – sonst liefe sie mit dem alten Skript weiter."""
    global _VERSION
    if _VERSION is None:
        import hashlib
        from pathlib import Path
        root = Path(__file__).parent
        h = hashlib.sha1()
        for rel in ("templates/board.html", "static/style.css", "static/chart-zoom.js", "board.py", "poster.py", "calc.py"):
            try:
                h.update((root / rel).read_bytes())
            except OSError:
                pass
        _VERSION = h.hexdigest()[:12]
    return _VERSION


def _check(token):
    """Prüft den Link-Code. Rückgabe: (Konfiguration, None) oder (None, Fehlerantwort)."""
    key = f"board-ip:{client_ip()}"
    wait = is_limited(key, current_app.config["TOKEN_FAILS_PER_IP"], 3600)
    if wait:
        return None, (render_template("error.html", code=429, title="Zu viele Versuche",
                                      text=f"Bitte in {minutes(wait)} erneut versuchen.", back="/"), 429)
    cfg = dashboard_config()
    if not (cfg["token"] and TOKEN_RE.match(token) and hmac.compare_digest(token, cfg["token"])):
        record(key)
        return None, (render_template("error.html", code=404, title="Link ungültig",
                                      text="Dieser Link zum Info-Dashboard ist nicht (mehr) gültig. Bitte bei der Kita "
                                           "nach dem aktuellen Link fragen.", back="/"), 404)
    return cfg, None


@bp.get("/anzeige/<token>/offen")
def open_tasks(token):
    """Für das Dashboard: IDs der noch offenen Tätigkeiten und "noch frei" – beim Weiterblättern abgefragt."""
    cfg, err = _check(token)
    if err:
        return jsonify({"error": "invalid"}), err[1]
    from .poster import free_text
    from .tasks import free_summary, open_tasks_for_poster
    kita = the_kita()
    free = free_summary(kita.id, published_only=True)
    text = ""
    if free["count"]:
        text = free_text(free["count"])
    ids = [t.id for t in open_tasks_for_poster(kita.id)] if cfg["tasks"] else []
    return jsonify({"open": ids, "free_text": text})


@bp.get("/anzeige/<token>")
def show(token):
    cfg, err = _check(token)
    if err:
        return err
    from markupsafe import Markup

    from .poster import _headline, ahead_text, fmt_h, fmt_whole, free_text, headline_parts, kita_summary, summary_subline
    from .tasks import open_tasks_for_poster
    kita = the_kita()
    d = kita_summary(kita)
    base = current_app.config["PUBLIC_BASE_URL"]
    tasks = []
    if cfg["tasks"]:
        for t in open_tasks_for_poster(kita.id):
            svg = qr_svg(f"{base}/app/taetigkeiten/{t.id}")
            tasks.append((t, Markup(svg.split("?>", 1)[1] if svg.startswith("<?xml") else svg)))
    # Info-Dashboard: alle Kennzahlen ohne Nachkommastellen
    return render_template("board.html", kita=kita, d=d, headline=headline_parts(_headline(d, fmt_whole)),
                           subline=summary_subline(d, fmt_whole), ahead=ahead_text(d["ahead"], fmt_whole), version=page_version(), free_text=free_text,
                           fmt_h=fmt_h, tasks=tasks, note=cfg["note"], show_tasks=cfg["tasks"],
                           refresh=max(30, current_app.config["BOARD_REFRESH_SECONDS"]))
