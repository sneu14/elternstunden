# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Smartphone-Web-App für Familien (Login per QR-Code-Token)."""
from datetime import date, timedelta
import re
from functools import wraps

from flask import (Blueprint, current_app, flash, g, jsonify, make_response, redirect, render_template,
                   request, url_for)
from sqlalchemy import func

from .calc import compute_status
from .settings import colors, logo_url
from .models import Family, WorkEntry, db
from .security import RateLimited, check_and_record, client_ip, is_limited, minutes, record
from .utils import FormError, check_work_date, parse_date, parse_hours

bp = Blueprint("family", __name__, url_prefix="/app")


TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
TOKEN_WINDOW = 3600


def _cookie_name():
    return current_app.config["FAMILY_COOKIE_NAME"]


def _token_blocked():
    """Sekunden bis zur Freigabe, wenn diese IP zu viele ungültige Tokens probiert hat."""
    return is_limited(f"token-ip:{client_ip()}", current_app.config["TOKEN_FAILS_PER_IP"], TOKEN_WINDOW)


def _token_failed(token):
    record(f"token-ip:{client_ip()}")
    current_app.logger.warning("Ungültiger Familien-Token (IP %s, Token %s…)", client_ip(), (token or "")[:4])


def _lookup(token):
    if not token or not TOKEN_RE.match(token):
        return None
    return Family.query.filter_by(token=token, active=True).first()


def _current_family():
    token = request.cookies.get(_cookie_name())
    if not token:
        return None
    f = _lookup(token)
    if not f:
        g.invalid_cookie = True
    return f


def _blocked_response(wait):
    return render_template("family/no_login.html", blocked=minutes(wait)), 429


def family_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        g.family = _current_family()
        if not g.family:
            # Tätigkeits-QR-Code (Aushang/Dashboard) ohne gültige Anmeldung gescannt?
            task_link = request.method == "GET" and re.fullmatch(r"/app/taetigkeiten/\d+", request.path) is not None
            if g.get("invalid_cookie"):
                # Cookie mit ungültigem Token (z.B. QR-Code neu gesetzt) -> zählt als Fehlversuch, Cookie löschen
                wait = _token_blocked()
                if not wait:
                    _token_failed(request.cookies.get(_cookie_name()))
                resp = make_response(*(_blocked_response(wait) if wait else
                                       (render_template("family/no_login.html", invalid=True, task_link=task_link), 401)))
                resp.delete_cookie(_cookie_name(), path="/", secure=current_app.config["SESSION_COOKIE_SECURE"])
            else:
                resp = make_response(render_template("family/no_login.html", task_link=task_link), 401)
            if task_link:
                # Ziel merken: nach dem Scannen des persönlichen QR-Codes direkt zur Tätigkeit
                resp.set_cookie("after_login", request.path, max_age=3600, path="/app/", httponly=True,
                                secure=current_app.config["SESSION_COOKIE_SECURE"], samesite="Lax")
            return resp
        return view(*args, **kwargs)
    return wrapped


@bp.route("/login/<token>", methods=["GET", "POST"])
def login(token):
    wait = _token_blocked()
    if wait:
        return _blocked_response(wait)
    f = _lookup(token)
    if not f:
        _token_failed(token)
        return render_template("family/no_login.html", invalid=True), 403
    current = _current_family()
    if current and current.id != f.id and request.method == "GET":
        # Auf diesem Gerät ist bereits eine andere Familie angemeldet: nicht stillschweigend umschalten
        # (Schutz davor, über einen fremden Link unbemerkt in eine andere Familie gewechselt zu werden).
        return render_template("family/switch.html", current=current, new=f, token=token)
    target = request.cookies.get("after_login", "")
    resp = redirect(target if re.fullmatch(r"/app/taetigkeiten/\d+", target) else url_for("family.home"))
    resp.delete_cookie("after_login", path="/app/")
    resp.set_cookie(_cookie_name(), f.token, max_age=current_app.config["FAMILY_COOKIE_DAYS"] * 86400,
                    path="/", httponly=True, secure=current_app.config["SESSION_COOKIE_SECURE"], samesite="Lax")
    return resp


@bp.post("/abmelden")
def logout():
    resp = redirect(url_for("family.home"))
    resp.delete_cookie(_cookie_name(), path="/", secure=current_app.config["SESSION_COOKIE_SECURE"])
    return resp


def new_family_entry(f, work_date, hours, description, person=None):
    """Prüft und erzeugt einen von der Familie eingereichten Eintrag (Status offen, noch nicht gespeichert).
    Wird für normale Einträge und für erledigte Tätigkeiten verwendet. Wirft FormError."""
    e = WorkEntry(family_id=f.id, source="family", status=WorkEntry.PENDING)
    e.work_date = check_work_date(parse_date(work_date), allow_future_days=0, max_days_back=f.kita.days_back)
    e.hours = parse_hours(hours, max_value=12)
    e.description = (description or "").strip()[:500]
    e.person = (person or "").strip()[:120] or None
    if not e.description:
        raise FormError("Bitte kurz beschreiben, was gemacht wurde.")
    cfg = current_app.config
    pending = WorkEntry.query.filter_by(family_id=f.id, status=WorkEntry.PENDING).count()
    if pending >= cfg["FAMILY_MAX_PENDING"]:
        raise FormError(f"Es sind bereits {pending} Einträge offen. Bitte warten Sie, bis diese geprüft wurden.")
    day_sum = (db.session.query(func.coalesce(func.sum(WorkEntry.hours), 0))
               .filter(WorkEntry.family_id == f.id, WorkEntry.work_date == e.work_date,
                       WorkEntry.status != WorkEntry.REJECTED).scalar())
    if float(day_sum) + float(e.hours) > 24:
        raise FormError("Für diesen Tag wären es mehr als 24 Stunden. Bitte Angaben prüfen.")
    try:
        check_and_record(f"submit-family:{f.id}", cfg["FAMILY_SUBMITS_PER_HOUR"], 3600)
    except RateLimited as rl:
        raise FormError(f"Zu viele Einträge in kurzer Zeit. Bitte in {minutes(rl.retry_after)} erneut versuchen.")
    return e


@bp.context_processor
def inject_task_counts():
    f = getattr(g, "family", None)
    if not f:
        return {}
    from .models import Task
    from .tasks import _visible_filter
    return {"task_counts": {
        "open": _visible_filter(Task.query.filter(Task.status == Task.OPEN), f).count(),
        "booked": Task.query.filter_by(status=Task.BOOKED, family_id=f.id).count(),
    }}


@bp.route("/", methods=["GET", "POST"])
@family_required
def home():
    f = g.family
    form = {}
    if request.method == "POST":
        form = request.form
        try:
            e = new_family_entry(f, form.get("work_date"), form.get("hours"), form.get("description"), form.get("person"))
            db.session.add(e)
            db.session.commit()
            flash("Danke! Die Stunden wurden eingereicht und werden nach Freigabe angerechnet.", "ok")
            return redirect(url_for("family.home"))
        except FormError as ex:
            db.session.rollback()
            flash(str(ex), "error")
    s = compute_status(f)
    entries = (WorkEntry.query.filter(WorkEntry.family_id == f.id, WorkEntry.work_date >= s.period.start,
                                      WorkEntry.work_date < s.period.end)
               .order_by(WorkEntry.work_date.desc(), WorkEntry.id.desc()).all())
    return render_template("family/home.html", f=f, s=s, entries=entries, form=form, today=date.today(),
                           suggestions=WorkEntry.suggestions(family_id=f.id, limit=100),
                           min_date=date.today() - timedelta(days=f.kita.days_back))


@bp.post("/eintrag/<int:eid>/loeschen")
@family_required
def entry_delete(eid):
    e = WorkEntry.query.filter_by(id=eid, family_id=g.family.id, status=WorkEntry.PENDING).first_or_404()
    db.session.delete(e)
    db.session.commit()
    flash("Eintrag zurückgezogen.", "ok")
    return redirect(url_for("family.home"))


@bp.get("/taetigkeiten")
@family_required
def tasks():
    from .tasks import booked_tasks_of, done_tasks_of, open_tasks_for
    f = g.family
    return render_template("family/tasks.html", f=f, open_tasks=open_tasks_for(f), booked=booked_tasks_of(f),
                           done=done_tasks_of(f), today=date.today(), max_booked=current_app.config["TASK_MAX_BOOKED"],
                           min_date=date.today() - timedelta(days=f.kita.days_back))


def _task_action_allowed(f):
    try:
        check_and_record(f"task-family:{f.id}", current_app.config["TASK_ACTIONS_PER_HOUR"], 3600)
        return True
    except RateLimited as rl:
        flash(f"Zu viele Aktionen in kurzer Zeit. Bitte in {minutes(rl.retry_after)} erneut versuchen.", "error")
        return False


@bp.get("/taetigkeiten/<int:tid>")
@family_required
def task_link(tid):
    """Direktaufruf einer Tätigkeit, z.B. über den QR-Code auf dem Aushang."""
    from .models import Task
    from .tasks import _visible_filter
    t = db.session.get(Task, tid)
    if t and t.status == Task.BOOKED and t.family_id == g.family.id:
        return redirect(url_for("family.tasks") + f"#t{tid}")
    if not t or t.status != Task.OPEN or not _visible_filter(Task.query.filter(Task.id == tid), g.family).first():
        flash("Diese Tätigkeit ist nicht mehr verfügbar – vielleicht hat sie schon jemand übernommen. "
              "Hier sehen Sie alle offenen Tätigkeiten.", "error")
        return redirect(url_for("family.tasks"))
    return redirect(url_for("family.tasks") + f"#t{tid}")


@bp.post("/taetigkeiten/<int:tid>/uebernehmen")
@family_required
def task_book(tid):
    from .tasks import book
    if _task_action_allowed(g.family):
        try:
            t = book(tid, g.family, current_app.config["TASK_MAX_BOOKED"])
            flash(f"Sie haben „{t.title}“ übernommen. Vielen Dank! Nach Erledigung tragen Sie hier die Stunden ein.", "ok")
        except FormError as e:
            db.session.rollback()
            flash(str(e), "error")
    return redirect(url_for("family.tasks") + "#meine")


@bp.post("/taetigkeiten/<int:tid>/zurueckgeben")
@family_required
def task_release(tid):
    from .tasks import release_by_family
    if _task_action_allowed(g.family):
        try:
            release_by_family(tid, g.family)
            flash("Die Tätigkeit ist wieder für alle freigegeben.", "ok")
        except FormError as e:
            flash(str(e), "error")
    return redirect(url_for("family.tasks"))


@bp.post("/taetigkeiten/<int:tid>/erledigt")
@family_required
def task_done(tid):
    from .tasks import complete
    form = request.form
    try:
        complete(tid, g.family, form.get("work_date"), form.get("hours"), form.get("note"), form.get("person"))
        flash("Danke! Die Tätigkeit ist erledigt, die Stunden werden nach Freigabe angerechnet.", "ok")
        return redirect(url_for("family.home"))
    except FormError as e:
        db.session.rollback()
        flash(str(e), "error")
    return redirect(url_for("family.tasks") + f"#t{tid}")


def _manifest_icon():
    from .settings import logo_info
    info = logo_info()
    if info:
        return {"src": logo_url(), "sizes": "any", "type": info[0]}
    return {"src": url_for("static", filename="icon.svg"), "sizes": "any", "type": "image/svg+xml"}


@bp.get("/manifest.webmanifest")
def manifest():
    # start_url enthält den Token, damit die App auch nach "Zum Home-Bildschirm" angemeldet ist
    # (iOS teilt Cookies nicht zwischen Safari und Home-Screen-Apps).
    f = _current_family()
    start = url_for("family.login", token=f.token) if f else url_for("family.home")
    return jsonify({
        "name": "Elternstunden",
        "short_name": "Elternstunden",
        "start_url": start,
        "scope": "/app/",
        "display": "standalone",
        "background_color": colors()["bg"],
        "theme_color": colors()["primary"],
        "icons": [_manifest_icon()],
    })
