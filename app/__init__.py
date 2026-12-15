# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
from datetime import date

from flask import Flask, redirect, url_for
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config
from .models import db

csrf = CSRFProtect()


def fmt_hours(value, sign=False, digits=2):
    """Stunden mit höchstens `digits` Nachkommastellen (kaufmännisch gerundet, Nullen am Ende entfallen)."""
    if value is None:
        return "–"
    from decimal import ROUND_HALF_UP, Decimal
    v = float(Decimal(str(float(value))).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))
    s = f"{v:+.{digits}f}" if sign else f"{v:.{digits}f}"
    s = s.rstrip("0").rstrip(".") if "." in s else s
    if s in ("+0", "-0"):
        s = "0"
    return s.replace(".", ",")


def fmt_euro(value):
    if value is None:
        return "–"
    s = f"{float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


def fmt_date(value):
    return value.strftime("%d.%m.%Y") if value else ""


ERRORS = {
    400: ("Ungültige Anfrage", "Die Anfrage konnte nicht verarbeitet werden. Bitte versuchen Sie es erneut."),
    403: ("Kein Zugriff", "Sie haben keine Berechtigung für diese Seite."),
    404: ("Seite nicht gefunden", "Die angeforderte Seite existiert nicht (mehr)."),
    405: ("Aktion nicht erlaubt", "Diese Aktion ist auf dieser Seite nicht möglich."),
    413: ("Datei zu groß", "Die hochgeladene Datei ist zu groß."),
    429: ("Zu viele Anfragen", "Bitte warten Sie einen Moment und versuchen Sie es dann erneut."),
    500: ("Interner Fehler", "Es ist ein unerwarteter Fehler aufgetreten. Bitte versuchen Sie es später erneut."),
}


def register_error_handlers(app):
    from flask import render_template, request
    from flask_wtf.csrf import CSRFError

    def render(code, title=None, text=None):
        if code >= 500:
            try:  # nach einem DB-Fehler ist die Sitzung unbrauchbar – sonst scheitert auch die Fehlerseite
                db.session.rollback()
            except Exception:  # noqa: BLE001
                pass
        t, x = ERRORS.get(code, ("Fehler", "Es ist ein Fehler aufgetreten."))
        back = "/admin/" if request.path.startswith("/admin") else "/app/"
        return render_template("error.html", code=code, title=title or t, text=text or x, back=back), code

    @app.errorhandler(CSRFError)
    def csrf_error(e):
        return render(400, "Sitzung abgelaufen",
                      "Das Formular war zu lange geöffnet oder die Sitzung ist abgelaufen. "
                      "Bitte die Seite neu laden und noch einmal absenden.")

    from .security import RateLimited, minutes

    @app.errorhandler(RateLimited)
    def rate_limited(e):
        body, code = render(429, text=e.description if e.description and "Too Many" not in e.description else
                            f"Bitte warten Sie {minutes(e.retry_after)} und versuchen Sie es dann erneut.")
        return body, code, {"Retry-After": str(e.retry_after)}

    for code in ERRORS:
        app.register_error_handler(code, lambda e, code=code: render(code))


def create_app(config=Config):
    app = Flask(__name__)
    app.config.from_object(config)
    # __Host--Präfix: Cookie nur über HTTPS, nur für diesen Host, nicht von Subdomains überschreibbar.
    # Browser akzeptieren das Präfix nur mit Secure -> ohne HTTPS (lokale Tests) normale Namen.
    secure = app.config["SESSION_COOKIE_SECURE"]
    app.config["SESSION_COOKIE_NAME"] = "__Host-session" if secure else "session"
    app.config["FAMILY_COOKIE_NAME"] = "__Host-family" if secure else "family_token"
    # Caddy setzt X-Forwarded-For/-Proto/-Host
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)

    @app.before_request
    def _backup_upload_limit():
        # Datensicherung einspielen: größere Dateien als das allgemeine Upload-Limit erlauben. Muss vor dem
        # CSRF-Schutz laufen, der das Formular schon vor der Route einliest – daher vor csrf.init_app registriert.
        from flask import request as _rq
        if _rq.path == "/admin/sicherung/import":
            _rq.max_content_length = app.config["BACKUP_MAX_BYTES"]
        elif _rq.path == "/admin/fotos":  # Fotos der Diashow (mehrere Handyfotos auf einmal)
            _rq.max_content_length = app.config["SLIDES_MAX_BYTES"]

    csrf.init_app(app)

    app.jinja_env.filters["hours"] = fmt_hours
    from .utils import de_key

    def sort_de(seq, attribute):
        """Wie |sort(attribute=…), aber in deutscher Ordnung (Umlaute nicht hinter Z)."""
        def get(x):
            for part in attribute.split("."):
                x = getattr(x, part, None)
            return de_key(x if isinstance(x, str) else str(x or ""))
        return sorted(seq, key=get)
    app.jinja_env.filters["sort_de"] = sort_de
    app.jinja_env.filters["d"] = fmt_date
    app.jinja_env.filters["euro"] = fmt_euro
    import json as _json
    # Gruppen einer Familie als JSON für data-Attribute (Familienauswahl mit Farben)
    app.jinja_env.filters["tags_json"] = lambda f: _json.dumps(
        [{"n": t.name, "c": t.color, "t": t.text_color} for t in (f.tags if f else [])], ensure_ascii=False)
    app.jinja_env.filters["todate"] = lambda s: date.fromisoformat(s) if s else None
    from datetime import datetime as _dt
    app.jinja_env.filters["todt"] = lambda s: _dt.fromisoformat(s) if s else None
    from .utils import now_local, to_local
    app.jinja_env.globals["now_local"] = now_local
    from .calc import STATUS as _STATUS
    app.jinja_env.globals["STATUS"] = _STATUS
    from .security import safe_admin_path
    app.jinja_env.globals["safe_back"] = lambda url, default: safe_admin_path(url) or default
    app.jinja_env.filters["dt"] = lambda v, fmt="%d.%m.%Y %H:%M": to_local(v).strftime(fmt) if v else ""
    app.jinja_env.globals["today"] = date.today

    from .admin import bp as admin_bp
    from . import admin_tasks  # noqa: F401 – registriert die Tätigkeiten-Routen am Admin-Blueprint
    from . import admin_fixed  # noqa: F401 – feste Tätigkeiten
    from . import admin_backup  # noqa: F401 – Datensicherung (JSON)
    from . import admin_slides  # noqa: F401 – Fotos für die Diashow
    from . import admin_entries  # noqa: F401 – Übersicht aller Stunden mit Export
    from . import admin_passkeys  # noqa: F401 – Passkeys (WebAuthn) für die Admin-Anmeldung
    from .family import bp as family_bp
    app.register_blueprint(admin_bp)
    app.register_blueprint(family_bp)
    from .board import bp as board_bp
    app.register_blueprint(board_bp)

    from . import cli
    cli.register(app)

    from .settings import colors, get_logo, logo_url, theme_css, thresholds
    app.jinja_env.globals.update(thresholds=thresholds, colors=colors, theme_css=theme_css, logo_url=logo_url)

    @app.get("/logo")
    def logo():
        from flask import abort, make_response
        from .settings import LOGO_TYPES
        asset = get_logo()
        # nur Bildtypen ausliefern – ein über die Datensicherung eingespieltes "Logo" mit anderem Typ
        # (z.B. text/html) würde sonst als Seite dieser Domain ausgeführt
        if not asset or asset.mimetype not in LOGO_TYPES:
            abort(404)
        resp = make_response(asset.data)
        resp.headers["Content-Type"] = asset.mimetype
        # URL enthält ?v=<Zeitstempel>, daher lange cachebar
        resp.headers["Cache-Control"] = "public, max-age=2592000"
        # Skripte im Logo (z.B. in SVGs) niemals ausführen
        resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        return resp

    @app.get("/")
    def index():
        return redirect(url_for("family.home"))

    @app.get("/datenschutz")
    def privacy_page():
        from flask import current_app, render_template, request
        from .models import Kita
        from .settings import privacy
        cfg = current_app.config
        return render_template(
            "privacy.html", p=privacy(), kitas=[k.name for k in Kita.query.limit(1)],
            family_cookie=cfg["FAMILY_COOKIE_NAME"], session_cookie=cfg["SESSION_COOKIE_NAME"],
            family_days=cfg["FAMILY_COOKIE_DAYS"], back="/admin/" if request.args.get("von") == "admin" else "/app/")

    @app.get("/healthz")
    def healthz():
        return "ok"

    register_error_handlers(app)

    from .security import global_rate_limit, security_headers
    app.before_request(global_rate_limit)
    app.after_request(security_headers)

    return app
