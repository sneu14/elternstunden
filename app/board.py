# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Info-Dashboard: Stand der Kita als Webseite (gleiche Inhalte wie der PDF-Aushang).
Zugang über einen geheimen, im Admin neu setzbaren Link – ohne Angaben zu einzelnen Familien."""
import hmac
import re

from flask import Blueprint, Response, current_app, jsonify, render_template, url_for

from .models import the_kita
from .qr import qr_svg
from .security import client_ip, is_limited, minutes, record
from .settings import dashboard_config, runtime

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
        for rel in ("templates/board.html", "templates/board_tasks.html", "templates/_board_task.html", "templates/_board_ticker.html",
                    "static/style.css", "static/ticker.js",
                    "static/chart-zoom.js", "board.py", "poster.py", "calc.py"):
            try:
                h.update((root / rel).read_bytes())
            except OSError:
                pass
        _VERSION = h.hexdigest()[:12]
    return _VERSION


def _check(token):
    """Prüft den Link-Code. Rückgabe: (Konfiguration, None) oder (None, Fehlerantwort)."""
    key = f"board-ip:{client_ip()}"
    wait = is_limited(key, runtime("TOKEN_FAILS_PER_IP"), 3600)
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


def _task_cards():
    """Offene Tätigkeiten mit QR-Code (SVG) für die Anzeigen: [(task, svg)]."""
    from markupsafe import Markup

    from .tasks import open_tasks_for_poster
    base = current_app.config["PUBLIC_BASE_URL"]
    out = []
    for t in open_tasks_for_poster():
        svg = qr_svg(f"{base}/app/taetigkeiten/{t.id}")
        out.append((t, Markup(svg.split("?>", 1)[1] if svg.startswith("<?xml") else svg)))
    return out


@bp.get("/anzeige/<token>/taetigkeiten")
def tasks_page(token):
    """Zweite Anzeige (1920×1080): offene Tätigkeiten mit QR-Codes (2/3) und Diashow mit Fotos (1/3)."""
    cfg, err = _check(token)
    if err:
        return err
    from .poster import free_text
    from .slides import slide_list
    from .tasks import free_summary
    n_free = free_summary(published_only=True)["count"]
    slides = [url_for("board.slide", token=token, sid=s.id) for s in slide_list()]
    return render_template("board_tasks.html", kita=the_kita(), tasks=_task_cards(), slides=slides,
                           slide_seconds=cfg["slide_seconds"], free=free_text(n_free) if n_free else "",
                           note=cfg["note"], version=page_version(), refresh=max(30, runtime("BOARD_REFRESH_SECONDS")))


@bp.get("/anzeige/<token>/foto/<int:sid>.jpg")
def slide(token, sid):
    cfg, err = _check(token)
    if err:
        return err
    from .models import Slide, db
    s = db.get_or_404(Slide, sid)
    return Response(s.data, mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@bp.get("/anzeige/<token>/offen")
def open_tasks(token):
    """Für das Dashboard: IDs der noch offenen Tätigkeiten und "noch frei" – beim Weiterblättern abgefragt."""
    cfg, err = _check(token)
    if err:
        return jsonify({"error": "invalid"}), err[1]
    from .poster import free_text
    from .tasks import free_summary, open_tasks_for_poster
    free = free_summary(published_only=True)
    text = ""
    if free["count"]:
        text = free_text(free["count"])
    ids = [t.id for t in open_tasks_for_poster()]  # auch für die Tätigkeiten-Anzeige (unabhängig von "tasks")
    return jsonify({"open": ids, "free_text": text})


@bp.get("/anzeige/<token>")
def show(token):
    cfg, err = _check(token)
    if err:
        return err
    from .poster import _headline, ahead_text, fmt_h, fmt_whole, free_text, headline_parts, kita_summary, summary_subline
    kita = the_kita()
    d = kita_summary(kita)
    tasks = _task_cards() if cfg["tasks"] else []
    # Info-Dashboard: alle Kennzahlen ohne Nachkommastellen
    return render_template("board.html", kita=kita, d=d, headline=headline_parts(_headline(d, fmt_whole)),
                           subline=summary_subline(d, fmt_whole), ahead=ahead_text(d["ahead"], fmt_whole), version=page_version(), free_text=free_text,
                           fmt_h=fmt_h, tasks=tasks, note=cfg["note"], show_tasks=cfg["tasks"],
                           refresh=max(30, runtime("BOARD_REFRESH_SECONDS")))
