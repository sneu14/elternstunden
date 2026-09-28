# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Sebastian Neu
"""Info-Dashboard: Stand der Kita als Webseite (gleiche Inhalte wie der PDF-Aushang).
Zugang über einen geheimen, im Admin neu setzbaren Link – ohne Angaben zu einzelnen Familien."""
import hmac
import re

from flask import Blueprint, current_app, render_template

from .models import the_kita
from .qr import qr_svg
from .security import client_ip, is_limited, minutes, record
from .settings import dashboard_config

bp = Blueprint("board", __name__)
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")


@bp.get("/anzeige/<token>")
def show(token):
    key = f"board-ip:{client_ip()}"
    wait = is_limited(key, current_app.config["TOKEN_FAILS_PER_IP"], 3600)
    if wait:
        return render_template("error.html", code=429, title="Zu viele Versuche",
                               text=f"Bitte in {minutes(wait)} erneut versuchen.", back="/"), 429
    cfg = dashboard_config()
    if not (cfg["token"] and TOKEN_RE.match(token) and hmac.compare_digest(token, cfg["token"])):
        record(key)
        return render_template("error.html", code=404, title="Link ungültig",
                               text="Dieser Link zum Info-Dashboard ist nicht (mehr) gültig. Bitte bei der Kita nach "
                                    "dem aktuellen Link fragen.", back="/"), 404
    from markupsafe import Markup

    from .poster import _headline, fmt_h, kita_summary, summary_subline
    from .tasks import open_tasks_for_poster
    kita = the_kita()
    d = kita_summary(kita)
    base = current_app.config["PUBLIC_BASE_URL"]
    tasks = []
    if cfg["tasks"]:
        for t in open_tasks_for_poster(kita.id):
            svg = qr_svg(f"{base}/app/taetigkeiten/{t.id}")
            tasks.append((t, Markup(svg.split("?>", 1)[1] if svg.startswith("<?xml") else svg)))
    return render_template("board.html", kita=kita, d=d, headline=_headline(d), subline=summary_subline(d),
                           fmt_h=fmt_h, tasks=tasks, note=cfg["note"],
                           refresh=max(30, current_app.config["BOARD_REFRESH_SECONDS"]))
