# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
import csv
import hashlib
import hmac
import io
import re
from datetime import date, timedelta
from functools import wraps

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect,
                   render_template, request, session, url_for)
from sqlalchemy import func

from . import fmt_hours
from .calc import (STATUS, active_families, ahead_summary, available_years, compute_status, compute_statuses, default_start,
                   families_for_year, monthly_series, pending_closings, period_for, purge_allowed, purge_year,
                   school_year_label, year_start, close_year, closing_deficits, closing_for, closing_preview)
from .mailer import error_text, render_status_mail, send_monthly, send_status_mail, smtp_send
from .models import TAG_PALETTE, the_kita, AdminUser, Asset, Task, Family, FamilyYear, Kita, KitaClosing, KitaPeriod, KitaYear, MailLog, Tag, WorkEntry, db, utcnow
from .qr import login_url, qr_inline, qr_svg
from .security import (RateLimited, check_and_record, clear, client_ip, dummy_password_check, is_limited, minutes,
                       password_fingerprint, record, safe_admin_path)
from .settings import (dashboard_config, save_dashboard_options, set_dashboard_token,
                       COLORS, HEX, LOGO_MAX_BYTES, PRIVACY_FIELDS, PRIVACY_MAX, privacy, save_privacy, LOGO_TYPES, colors, delete_logo, detect_image_type,
                       logo_info, logo_url, mail_app_link, mail_log_limit, reset_colors, save_mail_app_link, save_mail_log_limit, save_colors, save_logo, save_thresholds, thresholds, next_runs, schedule_config, runtime, runtime_config, runtime_source, RUNTIME_FIELDS, save_runtime)
from .backup import last_backup, list_backups
from .slides import slide_list
from .utils import FormError, check_work_date, family_key, parse_date, parse_decimal, parse_hours

bp = Blueprint("admin", __name__, url_prefix="/admin")


# ---------------------------------------------------------------- Auth

def _load_user():
    uid = session.get("admin_id")
    user = db.session.get(AdminUser, uid) if uid else None
    # Session ungültig, wenn Benutzer gelöscht oder Passwort inzwischen geändert wurde
    if user and not hmac.compare_digest(session.get("admin_fp", ""), password_fingerprint(user)):
        user = None
    g.admin = user
    return user


def _to_login():
    session.clear()
    nxt = safe_admin_path(request.full_path.rstrip("?"))
    return redirect(url_for("admin.login", next=nxt) if nxt else url_for("admin.login"))


def login_required(view):
    """Nur für die volle Administration. Benutzer mit eingeschränkter Rolle erhalten "Kein Zugriff"."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = _load_user()
        if not user:
            return _to_login()
        if not user.is_full_admin:
            if request.endpoint == "admin.dashboard":
                return redirect(url_for("admin.tasks"))
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def reviewer_required(view):
    """Stunden sehen und freigeben: volle Administration oder eingeschränkte Rolle mit zugeordneten Gruppen
    (dann nur Familien dieser Gruppen, siehe scope_entries)."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = _load_user()
        if not user:
            return _to_login()
        if not user.can_review:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def scope_entries(q):
    """Abfrage über WorkEntry (mit join(Family)) auf die Gruppen des angemeldeten Benutzers beschränken."""
    ids = g.admin.review_tag_ids
    if ids is None:
        return q
    return q.filter(Family.tags.any(Tag.id.in_(ids or [-1])))


def may_review(entry):
    ids = g.admin.review_tag_ids
    return ids is None or any(t.id in ids for t in entry.family.tags)


def staff_required(view):
    """Für alle angemeldeten Benutzer (Administration und Tätigkeiten-Verwaltung)."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not _load_user():
            return _to_login()
        return view(*args, **kwargs)
    return wrapped


def _start_session(user):
    session.clear()  # verhindert Session-Fixation
    session.permanent = True
    session["admin_id"] = user.id
    session["admin_fp"] = password_fingerprint(user)


@bp.context_processor
def inject():
    ctx = {"STATUS": STATUS}
    if getattr(g, "admin", None):
        ctx["open_tasks_count"] = Task.query.filter(Task.status != Task.DONE).count()
    if getattr(g, "admin", None) and g.admin.is_full_admin:
        ctx["has_tags"] = db.session.query(Tag.id).first() is not None
        ctx["runtime_form"] = _runtime_form
        ctx["pending_count"] = WorkEntry.query.filter_by(status=WorkEntry.PENDING).count()
    elif getattr(g, "admin", None) and g.admin.can_review:
        ctx["has_tags"] = True
        ctx["pending_count"] = scope_entries(WorkEntry.query.filter_by(status=WorkEntry.PENDING).join(Family)).count()
    return ctx


def login_target(u, nxt):
    """Ziel nach der Anmeldung: ?next= (nur sichere /admin-Pfade, bei eingeschränkter Rolle nur erlaubte)."""
    nxt = safe_admin_path(nxt)
    if not u.is_full_admin:  # eingeschränkte Rolle: Tätigkeiten, eigenes Konto, ggf. Stunden der Gruppen
        allowed = ("/admin/taetigkeiten", "/admin/konto") + (("/admin/freigaben", "/admin/stunden")
                                                            if u.can_review else ())
        nxt = nxt if nxt and nxt.startswith(allowed) else None
        return nxt or url_for("admin.tasks")
    return nxt or url_for("admin.dashboard")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        cfg = runtime_config()
        username = (request.form.get("username") or "").strip()[:80]
        password = (request.form.get("password") or "")[:1024]
        ip_key, user_key = f"login-ip:{client_ip()}", f"login-user:{username.lower()}"
        wait = max(is_limited(ip_key, cfg["LOGIN_FAILS_PER_IP"], 15 * 60),
                   is_limited(user_key, cfg["LOGIN_FAILS_PER_USER"], 60 * 60))
        if wait:
            current_app.logger.warning("Admin-Login gesperrt: Benutzer %r, IP %s", username, client_ip())
            flash(f"Zu viele fehlgeschlagene Anmeldeversuche. Bitte in {minutes(wait)} erneut versuchen.", "error")
            return render_template("admin/login.html"), 429
        u = AdminUser.query.filter_by(username=username).first() if username else None
        if u:
            ok = u.check_password(password)
        else:
            dummy_password_check(password)  # gleiche Laufzeit wie bei existierendem Benutzer
            ok = False
        if ok:
            clear(user_key)
            _start_session(u)
            current_app.logger.info("Admin-Login: %s (IP %s)", u.username, client_ip())
            return redirect(login_target(u, request.args.get("next")))
        record(ip_key, commit=False)
        record(user_key)
        current_app.logger.warning("Admin-Login fehlgeschlagen: Benutzer %r, IP %s", username, client_ip())
        flash("Benutzername oder Passwort falsch.", "error")
    return render_template("admin/login.html")


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("admin.login"))


def _mail_allowed():
    """Begrenzt manuelle Mail-Aktionen pro Admin (Schutz vor versehentlichem Massenversand/Spam)."""
    try:
        check_and_record(f"mail-admin:{g.admin.id}", runtime("MAIL_ACTIONS_PER_10MIN"), 600)
        return True
    except RateLimited as e:
        flash(f"Zu viele Mail-Aktionen in kurzer Zeit. Bitte in {minutes(e.retry_after)} erneut versuchen.", "error")
        return False


# ---------------------------------------------------------------- Helfer

def _tag_filter():
    """Gruppenfilter (?gruppe=<id>) und Liste aller Gruppen für die Auswahl – bei eingeschränkter Rolle nur
    die zugeordneten Gruppen."""
    tags = Tag.query.order_by(Tag.name).all()
    ids = g.admin.review_tag_ids if getattr(g, "admin", None) else None
    if ids is not None:
        tags = [t for t in tags if t.id in ids]
    tid = request.args.get("gruppe", type=int)
    tag = next((t for t in tags if t.id == tid), None)
    return (tag.id if tag else None), tag, tags


def _csv_text(value):
    """Schutz vor Formel-Injection beim Öffnen der CSV in Excel/LibreOffice."""
    value = value or ""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def _next_tag_color():
    used = {t.color for t in Tag.query.all()}
    return next((c for c in TAG_PALETTE if c not in used), TAG_PALETTE[Tag.query.count() % len(TAG_PALETTE)])


def _year_filter():
    """Ausgewähltes Kita-Jahr (?jahr=2025) oder None für das aktuelle, plus Auswahlliste."""
    years = available_years()
    year = request.args.get("jahr", type=int)
    if year is not None and not 2000 <= year <= 2100:
        year = None
    if year is not None and year not in years:
        years = sorted(set(years) | {year}, reverse=True)
    return year, years


def _entry_from_form(entry, form):
    entry.work_date = check_work_date(parse_date(form.get("work_date")), allow_future_days=31)
    entry.hours = parse_hours(form.get("hours"))
    entry.description = (form.get("description") or "").strip()[:500]
    entry.person = (form.get("person") or "").strip()[:120] or None
    if not entry.description:
        raise FormError("Bitte eine Beschreibung angeben.")


def _back(default):
    ref = safe_admin_path(request.form.get("back") or request.args.get("back"))
    return redirect(ref or default)


def _runtime_form(group):
    """Felder einer Gruppe von Betriebseinstellungen für das Formular: (Schlüssel, Feld, Wert, Herkunft).
    Passwörter werden nie ausgegeben – nur ob eines gespeichert ist."""
    out = []
    for key, f in RUNTIME_FIELDS.items():
        if f["group"] == group:
            value = runtime(key)
            out.append((key, f, bool(value) if f["kind"] == "password" else value, runtime_source(key)))
    return out


# ---------------------------------------------------------------- Dashboard

@bp.get("/")
@login_required
def dashboard():
    year, years = _year_filter()
    tag_id, tag, tags = _tag_filter()
    statuses = families_for_year(year, tag_id=tag_id)
    series = monthly_series(statuses, net=True)  # Übersicht: ohne Überträge, Soll um Überträge gekürzt
    counts = {k: 0 for k in STATUS}
    for s in statuses:
        counts[s.status] += 1
    totals = {
        "soll": sum(s.yearly_target for s in statuses),
        "soll_bisher": sum(s.target_to_date for s in statuses),
        "soll_netto": round(sum(s.net_yearly_target for s in statuses), 2),
        "soll_bisher_netto": round(sum(s.net_target_to_date for s in statuses), 2),
        "ahead": ahead_summary(statuses),
        "ist": sum(s.done for s in statuses),
        "offen": sum(s.pending for s in statuses),
        "betrag": sum(s.amount_to_date for s in statuses),
        "uebertrag": sum(s.carry_in for s in statuses),
        "uebertrag_neg": any(s.carry_in < 0 for s in statuses),
        "total": sum(s.total for s in statuses),
    }
    per_tag = {}
    for s in statuses:
        for t in s.family.tags:
            d = per_tag.setdefault(t.id, {"tag": t, "n": 0, "soll_bisher": 0, "ist": 0, "uebertrag": 0, "offen": 0})
            d["n"] += 1
            d["soll_bisher"] += s.target_to_date
            d["ist"] += s.total
            d["uebertrag"] += s.carry_in
            d["offen"] += s.pending
    per_tag = sorted(per_tag.values(), key=lambda d: d["tag"].name.lower())
    worst = sorted([s for s in statuses if s.deficit > 0], key=lambda s: -s.deficit)[:10]
    # Geleistete Stunden der letzten 7 Tage (heute eingeschlossen), passend zum Gruppenfilter
    since = date.today() - timedelta(days=6)
    recent_q = (WorkEntry.query.join(Family)
                .filter(WorkEntry.work_date >= since, WorkEntry.work_date <= date.today(),
                        WorkEntry.status != WorkEntry.REJECTED))
    if tag_id:
        recent_q = recent_q.filter(Family.tags.any(Tag.id == tag_id))
    recent = recent_q.order_by(WorkEntry.work_date.desc(), WorkEntry.id.desc()).limit(200).all()
    recent_sum = {
        "approved": sum(float(e.hours) for e in recent if e.status == WorkEntry.APPROVED),
        "pending": sum(float(e.hours) for e in recent if e.status == WorkEntry.PENDING),
        "families": len({e.family_id for e in recent}),
    }
    from .tasks import free_summary
    return render_template("admin/dashboard.html", tags=tags, tag=tag, per_tag=per_tag, open_closings=pending_closings(),
                           free=free_summary(tag_id), board_active=bool(dashboard_config()["token"]),
                           recent=recent, recent_sum=recent_sum, since=since, statuses=statuses, series=series, counts=counts,
                           totals=totals, worst=worst, years=years, year=year, cur_year=_current_year(),
                           periods=sorted({s.period.label for s in statuses}), school_year_label=school_year_label)


@bp.get("/aushang.pdf")
@login_required
def poster_pdf():
    """PDF-Aushang mit dem Stand der ganzen Kita (ohne Angaben zu einzelnen Familien)."""
    from .poster import build_poster
    year, _years = _year_filter()
    note = (request.args.get("hinweis") or "").strip()[:300]
    with_tasks = "1" in request.args.getlist("taetigkeiten") or "taetigkeiten" not in request.args
    info = {}
    pdf = build_poster(year, note, with_tasks=with_tasks, base_url=current_app.config["PUBLIC_BASE_URL"], info=info)
    current_app.logger.info("Aushang erstellt von %s: Tätigkeiten angehängt=%s, offene Tätigkeiten=%s, Tätigkeitsseiten=%s, "
                            "Kita-Jahr=%s, Parameter taetigkeiten=%s", g.admin.username, with_tasks,
                            info.get("open_tasks"), info.get("task_pages"), year or "aktuell",
                            request.args.getlist("taetigkeiten"))
    name = f"elternstunden_aushang_{the_kita().name}_{date.today()}.pdf"
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{name}"'})


def _current_year():
    k = the_kita()
    return period_for(k).year if k else date.today().year


# ---------------------------------------------------------------- Familien

@bp.get("/familien")
@login_required
def families():
    year, years = _year_filter()
    show_inactive = request.args.get("inaktiv") == "1"
    tag_id, tag, tags = _tag_filter()
    statuses = families_for_year(year, include_inactive=show_inactive, tag_id=tag_id)
    status_filter = request.args.get("status")
    if status_filter in STATUS:
        statuses = [s for s in statuses if s.status == status_filter]
    sort = request.args.get("sort")
    if sort == "rueckstand":
        statuses.sort(key=lambda s: -s.deficit)
    return render_template("admin/families.html", tags=tags, tag=tag, statuses=statuses,
                           show_inactive=show_inactive, status_filter=status_filter, sort=sort,
                           years=years, year=year, cur_year=_current_year(), school_year_label=school_year_label)


@bp.get("/familien/export.csv")
@login_required
def families_csv():
    year, _years = _year_filter()
    tag_id, _tag, _tags = _tag_filter()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Kita-Jahr", "Familie", "Gruppen", "E-Mail", "Jahressoll", "Soll bisher", "Geleistet", "Offen (nicht freigegeben)",
                "Übertrag aus Vorjahr", "Differenz", "Satz €/h", "Betrag bisher €", "Übertrag ins nächste Jahr", "Status"])
    for s in families_for_year(year, tag_id=tag_id):
        w.writerow([s.period.label, _csv_text(s.family.name),
                    _csv_text(", ".join(t.name for t in s.family.tags)), _csv_text(s.family.email),
                    *[f"{v:.2f}".replace(".", ",") for v in (s.yearly_target, s.target_to_date, s.done, s.pending,
                                                                  s.carry_in, s.diff, s.rate, s.amount_to_date,
                                                                  s.carry_result)],
                    s.status_label])
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=elternstunden_"
                             f"{year if year else 'aktuell'}_{date.today()}.csv"})


def _family_from_form(f, form):
    f.name = (form.get("name") or "").strip()
    if not f.name:
        raise FormError("Name fehlt.")
    f.parents = (form.get("parents") or "").strip() or None
    f.children = (form.get("children") or "").strip() or None
    f.email = (form.get("email") or "").strip() or None
    kita = f.kita or the_kita()  # eine Kita pro Instanz
    if not kita:
        raise FormError("Es ist keine Kita angelegt.")
    f.kita = kita
    f.hours_override = parse_decimal(form.get("hours_override"))
    f.entry_date = parse_date(form.get("entry_date"), required=False)
    f.exit_date = parse_date(form.get("exit_date"), required=False)
    f.active = form.get("active") == "1"
    f.send_mail = form.get("send_mail") == "1"
    f.note = (form.get("note") or "").strip() or None
    # Gruppen: ausgewählte vorhandene + neu eingegebene (durch Komma getrennt)
    selected = set(form.getlist("tags", type=int))
    tags = Tag.query.filter(Tag.id.in_(selected)).all() if selected else []
    for name in [n.strip()[:40] for n in (form.get("new_tags") or "").split(",")]:
        if not name:
            continue
        existing = Tag.query.filter(func.lower(Tag.name) == name.lower()).first()
        if not existing:
            existing = Tag(name=name, color=_next_tag_color())
            db.session.add(existing)
            db.session.flush()
        if existing not in tags:
            tags.append(existing)
    f.tags = sorted(tags, key=lambda t: t.name.lower())


@bp.route("/familien/neu", methods=["GET", "POST"])
@login_required
def family_new():
    if not the_kita():  # nur falls init-db nicht gelaufen ist
        db.session.add(Kita(name=current_app.config["KITA_NAME"]))
        db.session.commit()
    f = Family(active=True, send_mail=True, kita_id=the_kita().id)
    if request.method == "POST":
        try:
            _family_from_form(f, request.form)
            start_carry = parse_decimal(request.form.get("start_carry"))
            db.session.add(f)
            db.session.flush()
            if start_carry:
                year = request.form.get("start_carry_year", type=int) or period_for(f.kita).year
                db.session.add(FamilyYear(family_id=f.id, start_year=year, carry_in=start_carry, carry_manual=True,
                                          note="Start-Übertrag beim Anlegen"))
            db.session.commit()
            flash(f"Familie {f.name} angelegt.", "ok")
            return redirect(url_for("admin.family", fid=f.id))
        except FormError as e:
            db.session.rollback()
            flash(str(e), "error")
    return render_template("admin/family_form.html", f=f, all_tags=Tag.query.order_by(Tag.name).all(),
                           cur_year=_current_year(), school_year_label=school_year_label)


@bp.route("/familien/<int:fid>/bearbeiten", methods=["GET", "POST"])
@login_required
def family_edit(fid):
    f = db.get_or_404(Family, fid)
    if request.method == "POST":
        try:
            _family_from_form(f, request.form)
            db.session.commit()
            flash("Gespeichert.", "ok")
            return redirect(url_for("admin.family", fid=f.id))
        except FormError as e:
            db.session.rollback()
            flash(str(e), "error")
    return render_template("admin/family_form.html", f=f, all_tags=Tag.query.order_by(Tag.name).all())


@bp.post("/familien/<int:fid>/loeschen")
@login_required
def family_delete(fid):
    f = db.get_or_404(Family, fid)
    if request.form.get("confirm") != f.name:
        flash("Zum Löschen bitte den Familiennamen exakt eingeben.", "error")
        return redirect(url_for("admin.family_edit", fid=fid))
    from .tasks import reopen_for_deleted_family
    reopen_for_deleted_family(f.id)
    # Versandprotokoll enthält E-Mail-Adressen -> mitlöschen (Datenschutz)
    MailLog.query.filter_by(family_id=f.id).delete(synchronize_session=False)
    db.session.delete(f)
    db.session.commit()
    flash(f"Familie {f.name} inkl. aller Einträge und des Versandprotokolls gelöscht.", "ok")
    return redirect(url_for("admin.families"))


@bp.get("/familien/<int:fid>")
@login_required
def family(fid):
    f = db.get_or_404(Family, fid)
    start_year = request.args.get("jahr", type=int)
    s = compute_status(f, start_year=start_year)
    entries = (WorkEntry.query.filter(WorkEntry.family_id == f.id,
                                      WorkEntry.work_date >= s.period.start,
                                      WorkEntry.work_date < s.period.end)
               .order_by(WorkEntry.work_date.desc(), WorkEntry.id.desc()).all())
    years = available_years()
    if s.period.year not in years:
        years = sorted(set(years) | {s.period.year}, reverse=True)
    mails = MailLog.query.filter_by(family_id=f.id).order_by(MailLog.sent_at.desc()).limit(10).all()
    stored_years = [r.start_year for r in f.years]
    carry_years = sorted(set(years) | set(stored_years) | {s.period.year}, reverse=True)
    carry_rows = [compute_status(f, start_year=y) for y in carry_years]
    return render_template("admin/family.html", f=f, s=s, entries=entries, years=years, mails=mails,
                           qr=qr_inline(f), login_url=login_url(f), carry_rows=carry_rows,
                           notes={r.start_year: r.note for r in f.years},
                           closed_years={c.start_year for c in KitaClosing.query.filter_by(kita_id=f.kita_id)})


@bp.post("/familien/<int:fid>/uebertrag")
@login_required
def family_carry(fid):
    f = db.get_or_404(Family, fid)
    year = request.form.get("year", type=int)
    if not year or not 2000 <= year <= 2100:
        abort(400)
    row = FamilyYear.query.filter_by(family_id=f.id, start_year=year).first()
    back = url_for("admin.family", fid=f.id, jahr=request.form.get("jahr") or None) + "#uebertrag"
    try:
        if request.form.get("action") == "reset":
            # manuellen Wert verwerfen; war das Vorjahr schon abgeschlossen, gilt wieder dessen Ergebnis
            closed = closing_for(f.kita_id, year - 1)
            value = compute_status(f, start_year=year - 1).carry_result if closed else 0
            if row:
                row.carry_manual, row.note = False, None
                row.carry_in = value or None
                if row.carry_in is None and row.archived_done is None:
                    db.session.delete(row)
            elif value:
                db.session.add(FamilyYear(family_id=f.id, start_year=year, carry_in=value, carry_manual=False))
            db.session.commit()
            flash(f"Manueller Übertrag {school_year_label(year)} entfernt" +
                  (f" – es gilt wieder der Jahresabschluss ({fmt_hours(value)} h)." if closed else "."), "ok")
            return redirect(back)
        value = parse_decimal(request.form.get("carry"), required=True, allow_negative=True)
        if value > 1000:
            raise FormError("Der Übertrag darf höchstens 1000 Stunden betragen.")
        if value < -1000:
            raise FormError("Ein Rückstand (negativer Übertrag) darf höchstens 1000 Stunden betragen.")
        if value < 0 and not compute_status(f, start_year=year).member_days:
            raise FormError(f"Ein Rückstand kann nicht übertragen werden: Die Familie ist im Kita-Jahr "
                            f"{school_year_label(year)} nicht (mehr) dabei.")
        row = row or FamilyYear(family_id=f.id, start_year=year)
        row.carry_in, row.carry_manual = value, True
        row.note = (request.form.get("note") or "").strip()[:255] or None
        db.session.add(row)
        db.session.commit()
        flash(f"Übertrag in das Kita-Jahr {school_year_label(year)}: {fmt_hours(value)} h (manuell) gespeichert.", "ok")
    except FormError as e:
        db.session.rollback()
        flash(str(e), "error")
    return redirect(back)


@bp.get("/familien/<int:fid>/daten.pdf")
@login_required
def family_datasheet(fid):
    """PDF mit allen gespeicherten Daten der Familie (Auskunft nach Art. 15 DSGVO)."""
    from .datasheet import build_datasheet
    f = db.get_or_404(Family, fid)
    pdf = build_datasheet(f, g.admin.username)
    current_app.logger.info("Datenauskunft für Familie %s (id %s) erstellt durch %s", f.name, f.id, g.admin.username)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"datenauskunft_{f.name}_{date.today()}.pdf")
    return Response(pdf, mimetype="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})


@bp.post("/familien/<int:fid>/token")
@login_required
def family_token(fid):
    f = db.get_or_404(Family, fid)
    f.regenerate_token()
    db.session.commit()
    flash("Neuer QR-Code erstellt. Der alte Code ist ab sofort ungültig.", "ok")
    return redirect(url_for("admin.family", fid=fid))


@bp.get("/familien/<int:fid>/qr.svg")
@login_required
def family_qr_svg(fid):
    f = db.get_or_404(Family, fid)
    return Response(qr_svg(login_url(f)), mimetype="image/svg+xml",
                    headers={"Content-Disposition": f'inline; filename="qr_{f.id}.svg"'})


@bp.get("/qr-druck")
@login_required
def qr_print():
    ids = request.args.getlist("id", type=int)
    tag_id, _tag, _tags = _tag_filter()
    if ids:
        fams = sorted(Family.query.filter(Family.id.in_(ids)).all(), key=family_key)
    else:
        fams = [f for f in active_families() if not tag_id or any(t.id == tag_id for t in f.tags)]
    cards = [(f, qr_inline(f), login_url(f)) for f in fams]
    return render_template("admin/qr_print.html", cards=cards)


@bp.get("/familien/<int:fid>/stand-drucken")
@login_required
def family_print(fid):
    """Aktuellen Stand drucken – Inhalt wie die Status-Mail (gleiche Vorlage), statt des Links der persönliche
    QR-Code; dazu eine Druckleiste, die im Ausdruck nicht erscheint."""
    import re as _re

    from markupsafe import escape
    f = db.get_or_404(Family, fid)
    from .mailer import mail_logo
    _subject, _text, html = render_status_mail(compute_status(f), logo_src=logo_url() if mail_logo() else None,
                                               print_qr=qr_inline(f))  # auf Papier: QR-Code statt Link
    back = url_for("admin.family", fid=f.id)
    bar = ('<style>@media print{.print-bar{display:none!important}} '
           '*{-webkit-print-color-adjust:exact;print-color-adjust:exact} @page{size:A4;margin:12mm} '
           '.print-qr svg{width:100%;height:100%;display:block}</style>'
           '<div class="print-bar" style="font-family:Arial,sans-serif;text-align:center;padding:12px;'
           'background:#fff;border-bottom:1px solid #ddd">'
           '<button onclick="window.print()" style="font-size:15px;padding:8px 18px;cursor:pointer">Drucken</button> '
           f'<a href="{escape(back)}" style="margin-left:12px">Zurück zu Familie {escape(f.name)}</a></div>')
    html = _re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + bar, html, count=1)
    return Response(html, mimetype="text/html")


@bp.get("/familien/<int:fid>/mail-vorschau")
@login_required
def family_mail_preview(fid):
    f = db.get_or_404(Family, fid)
    from .mailer import mail_logo
    subject, text, html = render_status_mail(compute_status(f), logo_src=logo_url() if mail_logo() else None)
    return render_template("admin/mail_preview.html", f=f, subject=subject, text=text, html=html)


@bp.post("/familien/<int:fid>/mail")
@login_required
def family_mail(fid):
    f = db.get_or_404(Family, fid)
    if not f.email_list:
        flash("Für diese Familie ist keine E-Mail-Adresse hinterlegt.", "error")
        return redirect(url_for("admin.family", fid=fid))
    if not _mail_allowed():
        return redirect(url_for("admin.family", fid=fid))
    if send_status_mail(compute_status(f), manual=True):
        flash(f"Status-Mail an {', '.join(f.email_list)} gesendet.", "ok")
    else:
        flash("Versand fehlgeschlagen – siehe Mail-Protokoll.", "error")
    return redirect(url_for("admin.family", fid=fid))


# ---------------------------------------------------------------- Einträge

@bp.route("/eintraege/neu", methods=["GET", "POST"])
@login_required
def entry_new():
    fams = active_families()
    e = WorkEntry(work_date=date.today(), family_id=request.args.get("family", type=int))
    if request.method == "POST":
        try:
            f = db.session.get(Family, request.form.get("family_id", type=int))
            if not f:
                raise FormError("Bitte eine Familie auswählen.")
            e.family = f
            _entry_from_form(e, request.form)
            e.source = "admin"
            e.status = WorkEntry.APPROVED  # vom Admin erfasst = direkt freigegeben
            e.reviewed_at = utcnow()
            e.reviewed_by = g.admin.username
            db.session.add(e)
            db.session.commit()
            flash(f"{fmt_hours(e.hours)} h für {f.name} erfasst.", "ok")
            if request.form.get("again"):
                return redirect(url_for("admin.entry_new"))
            return _back(url_for("admin.family", fid=f.id))
        except FormError as ex:
            db.session.rollback()
            flash(str(ex), "error")
    return render_template("admin/entry_form.html", e=e, families=fams, suggestions=WorkEntry.suggestions())


@bp.route("/eintraege/<int:eid>/bearbeiten", methods=["GET", "POST"])
@login_required
def entry_edit(eid):
    e = db.get_or_404(WorkEntry, eid)
    if request.method == "POST":
        try:
            _entry_from_form(e, request.form)
            db.session.commit()
            flash("Eintrag gespeichert.", "ok")
            return _back(url_for("admin.family", fid=e.family_id))
        except FormError as ex:
            db.session.rollback()
            flash(str(ex), "error")
    return render_template("admin/entry_form.html", e=e, families=None, suggestions=WorkEntry.suggestions())


@bp.post("/eintraege/<int:eid>/loeschen")
@login_required
def entry_delete(eid):
    e = db.get_or_404(WorkEntry, eid)
    fid = e.family_id
    db.session.delete(e)
    db.session.commit()
    flash("Eintrag gelöscht.", "ok")
    return _back(url_for("admin.family", fid=fid))


def _review(entries, status, note=None):
    for e in entries:
        e.status = status
        e.reviewed_at = utcnow()
        e.reviewed_by = g.admin.username
        # Grund nur bei Ablehnung; bei Freigabe/Zurücksetzen alten Grund entfernen
        e.review_note = ((note or "").strip()[:255] or None) if status == WorkEntry.REJECTED else None
    db.session.commit()


@bp.get("/freigaben")
@reviewer_required
def approvals():
    tag_id, tag, tags = _tag_filter()
    pending = scope_entries(WorkEntry.query.filter_by(status=WorkEntry.PENDING).join(Family))
    recent = scope_entries(WorkEntry.query.filter(WorkEntry.status != WorkEntry.PENDING,
                                                  WorkEntry.source == "family").join(Family))
    total_pending = pending.count()
    if tag_id:
        pending = pending.filter(Family.tags.any(Tag.id == tag_id))
        recent = recent.filter(Family.tags.any(Tag.id == tag_id))
    return render_template("admin/approvals.html", entries=pending.order_by(WorkEntry.created_at).all(),
                           recent=recent.order_by(WorkEntry.reviewed_at.desc()).limit(15).all(),
                           tags=tags, tag=tag, total_pending=total_pending)


@bp.post("/eintraege/<int:eid>/status")
@reviewer_required
def entry_status(eid):
    e = db.get_or_404(WorkEntry, eid)
    if not may_review(e):
        abort(403)
    action = request.form.get("action")
    status = {"approve": WorkEntry.APPROVED, "reject": WorkEntry.REJECTED, "reset": WorkEntry.PENDING}.get(action)
    if not status:
        abort(400)
    _review([e], status, request.form.get("note", "").strip() if action == "reject" else None)
    flash(f"Eintrag von {e.family.name} ({fmt_hours(e.hours)} h): {e.status_label}"
          + (f" – Grund: {e.review_note}" if e.review_note else "") + ".", "ok")
    return _back(url_for("admin.approvals"))


@bp.post("/freigaben/sammel")
@reviewer_required
def approvals_bulk():
    ids = request.form.getlist("ids", type=int)
    action = request.form.get("action")
    status = {"approve": WorkEntry.APPROVED, "reject": WorkEntry.REJECTED}.get(action)
    if not ids or not status:
        flash("Keine Einträge ausgewählt.", "error")
        return _back(url_for("admin.approvals"))
    entries = scope_entries(WorkEntry.query.join(Family).filter(WorkEntry.id.in_(ids),
                                                                WorkEntry.status == WorkEntry.PENDING)).all()
    _review(entries, status, request.form.get("note") if status == WorkEntry.REJECTED else None)
    note = entries[0].review_note if entries and status == WorkEntry.REJECTED else None
    flash(f"{len(entries)} Einträge {'freigegeben' if status == WorkEntry.APPROVED else 'abgelehnt'}"
          + (f" – Grund: {note}" if note else "") + ".", "ok")
    return _back(url_for("admin.approvals"))


# ---------------------------------------------------------------- CSV-Import

def _import_key():
    return f"import-{g.admin.id}"


@bp.route("/import", methods=["GET", "POST"])
@login_required
def csv_import():
    from .importer import MAX_BYTES, import_rows, parse_csv
    approve = request.form.get("approve", "1") == "1"
    action = request.form.get("action")

    if request.method == "POST" and action == "preview":
        file = request.files.get("file")
        if not file or not file.filename:
            flash("Bitte eine CSV-Datei auswählen.", "error")
            return redirect(url_for("admin.csv_import"))
        data = file.read(MAX_BYTES + 1)
        res = parse_csv(data)
        if res.fatal:
            flash(res.fatal, "error")
            return redirect(url_for("admin.csv_import"))
        # Datei bis zur Bestätigung zwischenspeichern (pro Admin, wird beim Import gelöscht)
        asset = db.session.get(Asset, _import_key()) or Asset(key=_import_key(), mimetype="text/csv")
        asset.data, asset.updated_at = data, utcnow()
        db.session.add(asset)
        db.session.commit()
        return render_template("admin/import.html", res=res, approve=approve,
                               digest=hashlib.sha256(data).hexdigest(), filename=file.filename)

    if request.method == "POST" and action == "import":
        asset = db.session.get(Asset, _import_key())
        if not asset or hashlib.sha256(asset.data).hexdigest() != request.form.get("digest"):
            flash("Die Vorschau ist nicht mehr aktuell. Bitte die Datei erneut hochladen.", "error")
            return redirect(url_for("admin.csv_import"))
        res = parse_csv(asset.data)
        n = import_rows(res, g.admin.username, approve=approve)
        db.session.delete(asset)
        db.session.commit()
        skipped = len(res.rows) - n
        flash(f"{n} Einträge importiert{' und freigegeben' if approve else ' (zur Freigabe)'}"
              f"{f', {skipped} Zeilen übersprungen' if skipped else ''}.", "ok")
        current_app.logger.info("CSV-Import durch %s: %s Einträge", g.admin.username, n)
        return redirect(url_for("admin.families") if approve else url_for("admin.approvals"))

    return render_template("admin/import.html", res=None, approve=True)


@bp.get("/import/vorlage.csv")
@login_required
def csv_import_template():
    fams = [_csv_text(f.name).replace(";", ",") for f in active_families()[:2]] or ["Müller", "Schmidt"]
    lines = ["Familienname;Datum;Stunden;Tätigkeit",
             f"{fams[0]};{date.today().replace(day=1).strftime('%d.%m.%Y')};2,5;Gartenaktion",
             f"{fams[-1]};{date.today().strftime('%d.%m.%Y')};1;Kuchen für das Sommerfest"]
    return Response("\ufeff" + "\r\n".join(lines) + "\r\n", mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=stunden_import_vorlage.csv"})


# ---------------------------------------------------------------- Kitas

@bp.route("/kitas", methods=["GET", "POST"])
@login_required
def kitas():
    k = the_kita()  # eine Instanz = eine Kita; weitere Kitas bitte als eigene Instanz betreiben
    if not k:
        abort(404)
    if request.method == "POST":
        try:
            k.name = (request.form.get("name") or "").strip()
            if not k.name:
                raise FormError("Name fehlt.")
            k.yearly_hours = parse_decimal(request.form.get("yearly_hours"), required=True)
            m = request.form.get("year_start_month", type=int)
            if not m or not 1 <= m <= 12:
                raise FormError("Startmonat muss zwischen 1 und 12 liegen.")
            k.year_start_month = m
            k.contact_email = (request.form.get("contact_email") or "").strip() or None
            days = request.form.get("entry_days_back", type=int)
            if days is None or not 0 <= days <= 365:
                raise FormError("Rückwirkendes Eintragen: bitte 0 bis 365 Tage angeben.")
            k.entry_days_back = days
            limit = parse_decimal(request.form.get("max_carry_deficit"))
            if limit is not None and limit > 1000:
                raise FormError("Rückstand übertragen: höchstens 1000 Stunden.")
            k.max_carry_deficit = limit or None
            db.session.add(k)
            db.session.commit()
            flash(f"Kita {k.name} gespeichert.", "ok")
        except FormError as e:
            db.session.rollback()
            flash(str(e), "error")
        except Exception:
            db.session.rollback()
            flash("Speichern fehlgeschlagen (Name bereits vergeben?).", "error")
        return redirect(url_for("admin.kitas"))
    from .calc import first_year
    return render_template("admin/kitas.html", k=k, period_for=period_for, kita_years=_kita_years,
                           first_kita_year=first_year(), school_year_label=school_year_label)


def _kita_years(k):
    """Zeilen für die Tabelle der Kita-Jahre (neuestes zuerst)."""
    cur = period_for(k).year
    rates = {y.start_year: float(y.hourly_rate) for y in k.years}
    starts = {p.start_year: p.start_date for p in k.periods}
    first = min([cur, *rates, *starts, *available_years()])
    rows, effective = [], 0.0
    for year in range(first, cur + 2):
        if year in rates:
            effective = rates[year]
        p = period_for(k, start_year=year)
        rows.append({
            "year": year, "label": school_year_label(year), "current": year == cur,
            "rate": rates.get(year), "effective_rate": effective,
            "start": starts.get(year), "default_start": default_start(k, year),
            "effective_start": p.start, "last_day": p.last_day, "months": len(p.months),
            "over": p.end <= date.today(),
            "closing": closing_for(k.id, year),
            "purge_blocked": purge_allowed(k, year),
            "entries": WorkEntry.query.join(Family).filter(Family.kita_id == k.id, WorkEntry.work_date >= p.start,
                                                            WorkEntry.work_date < p.end).count(),
        })
    return list(reversed(rows))


def _check_starts(k, starts):
    """Prüft, dass die Kita-Jahre lückenlos aufeinander folgen und plausibel lang sind."""
    st = lambda y: starts.get(y) or default_start(k, y)  # noqa: E731
    for year, d in starts.items():
        if d.year != year:
            raise FormError(f"Der Beginn des Kita-Jahres {school_year_label(year)} muss im Jahr {year} liegen.")
    years = set(starts) | {p.start_year for p in k.periods}
    for year in range(min(years, default=0) - 1, max(years, default=0) + 1) if years else []:
        days = (st(year + 1) - st(year)).days
        if not 180 <= days <= 550:
            raise FormError(f"Kita-Jahr {school_year_label(year)} wäre {days} Tage lang "
                            f"({st(year).strftime('%d.%m.%Y')} bis {(st(year + 1) - timedelta(days=1)).strftime('%d.%m.%Y')}). "
                            "Erlaubt sind etwa 6 bis 18 Monate.")


@bp.post("/kitas/<int:kid>/jahre")
@login_required
def kita_years(kid):
    k = db.get_or_404(Kita, kid)
    rates = {y.start_year: y for y in k.years}
    periods = {p.start_year: p for p in k.periods}
    try:
        new_starts = {y: p.start_date for y, p in periods.items()}
        for field, raw in request.form.items():
            if field.startswith("start_"):
                year = int(field[6:])
                d = parse_date(raw, required=False)
                if d is None or d == default_start(k, year):
                    new_starts.pop(year, None)
                else:
                    new_starts[year] = d
        _check_starts(k, new_starts)
        for year, p in periods.items():
            if year not in new_starts:
                db.session.delete(p)
        for year, d in new_starts.items():
            if year in periods:
                periods[year].start_date = d
            else:
                db.session.add(KitaPeriod(kita=k, start_year=year, start_date=d))
        for field, raw in request.form.items():
            if not field.startswith("rate_"):
                continue
            year = int(field[5:])
            rate = parse_decimal(raw)
            if rate is None:
                if year in rates:
                    db.session.delete(rates[year])
            elif year in rates:
                rates[year].hourly_rate = rate
            else:
                db.session.add(KitaYear(kita=k, start_year=year, hourly_rate=rate))
        fy = request.form.get("first_year", type=int)
        if fy is not None:
            from .calc import set_first_year
            if not period_for(k).year - 15 <= fy <= period_for(k).year:
                raise FormError("Ungültiges erstes Kita-Jahr.")
            db.session.commit()
            set_first_year(fy)
        db.session.commit()
        flash(f"Kita-Jahre für {k.name} gespeichert.", "ok")
    except FormError as e:
        db.session.rollback()
        flash(str(e), "error")
    except ValueError:
        db.session.rollback()
        flash("Ungültige Eingabe.", "error")
    return redirect(url_for("admin.kitas") + f"#kita-{k.id}")


@bp.route("/kitas/<int:kid>/jahre/<int:year>/abschluss", methods=["GET", "POST"])
@login_required
def kita_close(kid, year):
    k = db.get_or_404(Kita, kid)
    p = period_for(k, start_year=year)
    if p.end > date.today():
        flash(f"Das Kita-Jahr {school_year_label(year)} läuft noch bis {p.last_day.strftime('%d.%m.%Y')}.", "error")
        return redirect(url_for("admin.kitas") + f"#kita-{k.id}")
    if request.method == "POST":
        n, hours = close_year(k, year, g.admin.username)
        current_app.logger.info("Jahresabschluss %s %s durch %s: %s Familien, %s h", k.name, year, g.admin.username, n, hours)
        nd, hd = closing_deficits(k, year)
        flash(f"Jahresabschluss {school_year_label(year)} durchgeführt: {n} Familien übertragen zusammen {fmt_hours(hours)} h "
              f"ins Kita-Jahr {school_year_label(year + 1)}" +
              (f"; {nd} Familien übernehmen zusammen {fmt_hours(hd)} h Rückstand." if nd else "."), "ok")
        return redirect(url_for("admin.kitas") + f"#kita-{k.id}")
    pending = (WorkEntry.query.join(Family).filter(Family.kita_id == k.id, WorkEntry.status == WorkEntry.PENDING,
                                                    WorkEntry.work_date >= p.start, WorkEntry.work_date < p.end).count())
    return render_template("admin/closing.html", k=k, p=p, year=year, label=school_year_label(year),
                           next_label=school_year_label(year + 1), rows=closing_preview(k, year),
                           deficits=closing_deficits(k, year) if closing_for(k.id, year) else (0, 0),
                           closing=closing_for(k.id, year), next_closing=closing_for(k.id, year + 1), pending=pending)


@bp.route("/kitas/<int:kid>/jahre/<int:year>/bereinigen", methods=["GET", "POST"])
@login_required
def kita_purge(kid, year):
    k = db.get_or_404(Kita, kid)
    p = period_for(k, start_year=year)
    reason = purge_allowed(k, year)
    if reason:
        flash(reason, "error")
        return redirect(url_for("admin.kitas") + f"#kita-{k.id}")
    q = WorkEntry.query.join(Family).filter(Family.kita_id == k.id, WorkEntry.work_date >= p.start,
                                            WorkEntry.work_date < p.end)
    counts = {st: q.filter(WorkEntry.status == st).count() for st in (WorkEntry.APPROVED, WorkEntry.PENDING, WorkEntry.REJECTED)}
    if request.method == "POST":
        if request.form.get("confirm") != school_year_label(year):
            flash(f"Zur Bestätigung bitte „{school_year_label(year)}“ eingeben.", "error")
        else:
            n = purge_year(k, year)
            current_app.logger.info("Kita-Jahr %s von %s bereinigt durch %s: %s Einträge", year, k.name, g.admin.username, n)
            flash(f"{n} Einträge aus dem Kita-Jahr {school_year_label(year)} gelöscht. Die Jahressummen bleiben "
                  "gespeichert.", "ok")
            return redirect(url_for("admin.kitas") + f"#kita-{k.id}")
    return render_template("admin/purge.html", k=k, p=p, year=year, label=school_year_label(year), counts=counts)


# ---------------------------------------------------------------- Einstellungen

@bp.route("/einstellungen", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        action = request.form.get("action", "thresholds")
        try:
            if action == "thresholds":
                green = parse_decimal(request.form.get("green"), required=True)
                yellow = parse_decimal(request.form.get("yellow"), required=True)
                red = parse_decimal(request.form.get("red"), required=True)
                if not green <= yellow <= red:
                    raise FormError("Die Grenzen müssen aufsteigend sein: grün ≤ gelb ≤ rot.")
                save_thresholds(float(green), float(yellow), float(red))
                flash("Farbgrenzen gespeichert.", "ok")
            elif action == "amount":
                from .settings import save_amount_from
                try:
                    save_amount_from(request.form.get("amount_from"))
                except ValueError as e:
                    raise FormError(str(e)) from None
                flash("Anzeige der Beträge gespeichert.", "ok")
            elif action == "colors":
                values = {k: (request.form.get("color_" + k) or "").strip() for k in COLORS}
                bad = [COLORS[k][0] for k, v in values.items() if not HEX.match(v)]
                if bad:
                    raise FormError("Ungültige Farbe bei: " + ", ".join(bad) + " (Format #rrggbb).")
                save_colors(values)
                flash("Farben gespeichert.", "ok")
            elif action == "colors_reset":
                reset_colors()
                flash("Farben auf Standard zurückgesetzt.", "ok")
            elif action == "logo_upload":
                file = request.files.get("logo")
                if not file or not file.filename:
                    raise FormError("Bitte eine Bilddatei auswählen.")
                data = file.read(LOGO_MAX_BYTES + 1)
                if len(data) > LOGO_MAX_BYTES:
                    raise FormError("Das Logo darf höchstens 1 MB groß sein.")
                mimetype = detect_image_type(data)
                if not mimetype:
                    raise FormError("Unbekanntes Dateiformat. Erlaubt sind PNG, JPEG, GIF, WebP und SVG.")
                save_logo(data, mimetype)
                flash(f"Logo ({LOGO_TYPES[mimetype]}) gespeichert.", "ok")
            elif action == "privacy":
                contact = (request.form.get("contact") or "").strip()
                if contact and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact):
                    raise FormError("Bitte eine gültige E-Mail-Adresse für Datenschutzanfragen angeben.")
                too_long = [PRIVACY_FIELDS[k][0] for k in PRIVACY_FIELDS if len((request.form.get(k) or "").strip()) > PRIVACY_MAX]
                if too_long:
                    raise FormError(f"Höchstens {PRIVACY_MAX} Zeichen pro Feld: " + ", ".join(too_long))
                save_privacy(request.form)
                flash("Datenschutzhinweise gespeichert.", "ok")
            elif action == "tag_save":
                tid = request.form.get("tag_id", type=int)
                t = db.session.get(Tag, tid) if tid else Tag()
                if tid and not t:
                    raise FormError("Gruppe nicht gefunden.")
                name = (request.form.get("tag_name") or "").strip()
                color = (request.form.get("tag_color") or "").strip().lower()
                if not 1 <= len(name) <= 40:
                    raise FormError("Der Gruppenname muss 1 bis 40 Zeichen lang sein.")
                if not HEX.match(color):
                    color = _next_tag_color()
                dup = Tag.query.filter(func.lower(Tag.name) == name.lower(), Tag.id != (t.id or 0)).first()
                if dup:
                    raise FormError(f"Eine Gruppe „{dup.name}“ gibt es bereits.")
                t.name, t.color = name, color
                t.description = (request.form.get("tag_description") or "").strip()[:200] or None
                db.session.add(t)
                db.session.commit()
                flash(f"Gruppe „{t.name}“ gespeichert.", "ok")
            elif action == "tag_delete":
                t = db.session.get(Tag, request.form.get("tag_id", type=int))
                if t:
                    name = t.name
                    db.session.delete(t)
                    db.session.commit()
                    flash(f"Gruppe „{name}“ gelöscht. Die Familien selbst bleiben erhalten.", "ok")
            elif action == "board_new":
                import secrets as _secrets
                set_dashboard_token(_secrets.token_urlsafe(32))
                current_app.logger.info("Info-Dashboard-Link neu gesetzt durch %s", g.admin.username)
                flash("Neuer Link für das Info-Dashboard erzeugt. Der bisherige Link ist ab sofort ungültig.", "ok")
            elif action == "board_off":
                set_dashboard_token(None)
                flash("Info-Dashboard deaktiviert – der Link funktioniert nicht mehr.", "ok")
            elif action == "board_save":
                save_dashboard_options(request.form.get("board_note"), "1" in request.form.getlist("board_tasks"),
                                       request.form.get("slide_seconds", type=int))
                flash("Einstellungen für das Info-Dashboard gespeichert.", "ok")
            elif action in ("runtime_limits", "runtime_board"):
                try:
                    save_runtime(action.split("_", 1)[1], request.form)
                except ValueError as e:
                    raise FormError(str(e)) from None
                flash("Einstellungen gespeichert.", "ok")
            elif action == "logo_delete":
                delete_logo()
                flash("Logo entfernt.", "ok")
            elif action == "schedule":
                from .settings import save_schedule
                try:
                    save_schedule(request.form.get("mail_cron"), request.form.get("fixed_cron"),
                                  request.form.get("backup_cron"))
                    save_runtime("schedule", request.form)
                except ValueError as e:
                    raise FormError(str(e)) from None
                flash("Zeitplan gespeichert. Der Scheduler übernimmt ihn innerhalb einer Minute.", "ok")
            else:
                abort(400)
        except FormError as e:
            db.session.rollback()
            flash(str(e), "error")
        anchor = {"tag": "gruppen", "board": "dashboard", "runtime": "limits" if action == "runtime_limits" else "dashboard"
                  }.get(action.split("_")[0], action.split("_")[0])
        return redirect(url_for("admin.settings") + "#" + anchor)
    defaults = {"green": current_app.config["THRESHOLD_GREEN"], "yellow": current_app.config["THRESHOLD_YELLOW"],
                "red": current_app.config["THRESHOLD_RED"]}
    return render_template("admin/settings.html", t=thresholds(), defaults=defaults, color_fields=COLORS,
                           current_colors=colors(), logo=logo_info(), privacy=privacy(),
                           privacy_fields=PRIVACY_FIELDS, privacy_max=PRIVACY_MAX,
                           all_tags=Tag.query.order_by(Tag.name).all(), next_tag_color=_next_tag_color(),
                           board=dashboard_config(), schedule=schedule_config(), next_runs=next_runs,
                           slides=slide_list(), backups=list_backups(), last_backup=last_backup(),
                           backup_keep=runtime("BACKUP_KEEP_DAYS"), amount_choices=_amount_choices(),
                           **_mail_context())


# ---------------------------------------------------------------- Mail

def _settings(anchor):
    return redirect(url_for("admin.settings") + "#" + anchor)


@bp.route("/mail", methods=["GET", "POST"])
@login_required
def mail():
    """E-Mail-Einstellungen und -Aktionen; die Formulare stehen in den Einstellungen (Gruppe "E-Mail")."""
    if request.method == "POST":
        action = request.form.get("action")
        if action in ("monthly", "test") and not _mail_allowed():
            return _settings("monatsversand" if action == "monthly" else "testmail")
        if action == "monthly":
            ok, fail, skipped = send_monthly(force=request.form.get("force") == "1")
            flash(f"Monatsversand: {ok} gesendet, {fail} fehlgeschlagen, {skipped} übersprungen.",
                  "ok" if not fail else "error")
        elif action == "app_link":
            on = "1" in request.form.getlist("app_link")  # verstecktes Feld "0" + Checkbox "1"
            save_mail_app_link(on)
            flash("Status-Mails enthalten jetzt den persönlichen Link zur Eltern-App." if on else
                  "Status-Mails enthalten jetzt keinen Link zur Eltern-App (nur zur Information).", "ok")
            return _settings("inhalt")
        elif action == "log_limit":
            n = request.form.get("limit", type=int)
            if n is None or not 0 <= n <= 100000:
                flash("Bitte eine Zahl zwischen 0 und 100000 angeben (0 = alle).", "error")
            else:
                save_mail_log_limit(n)
                flash(f"Protokoll zeigt jetzt {'alle' if n == 0 else f'die letzten {n}'} Einträge.", "ok")
            return _settings("protokoll")
        elif action == "smtp":
            try:
                save_runtime("mail", request.form)
                flash("E-Mail-Einstellungen gespeichert.", "ok")
            except ValueError as e:
                flash(str(e), "error")
            return _settings("smtp")
        elif action == "test":
            to = (request.form.get("to") or "").strip()
            try:
                smtp_send([to], "Testmail Elternstunden", "Der Mailversand funktioniert.")
                flash(f"Testmail an {to} gesendet.", "ok")
            except Exception as e:  # noqa: BLE001
                flash(f"Fehler: {error_text(e)}", "error")
            return _settings("testmail")
        return _settings("monatsversand")
    return _settings("g-email")


def _mail_context():
    """Inhalte der Gruppe "E-Mail" in den Einstellungen."""
    limit = mail_log_limit()
    q = MailLog.query.order_by(MailLog.sent_at.desc())
    return {"mail_logs": (q.limit(limit) if limit else q).all(), "mail_limit": limit, "mail_total": MailLog.query.count(),
            "smtp_host": runtime("SMTP_HOST"), "mail_from": runtime("MAIL_FROM"), "app_link": mail_app_link()}


# ---------------------------------------------------------------- Admins

@bp.route("/benutzer", methods=["GET", "POST"])
@login_required
def users():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create":
            name = (request.form.get("username") or "").strip()
            pw = request.form.get("password") or ""
            if not re.fullmatch(r"[A-Za-z0-9._@-]{2,80}", name):
                flash("Benutzername: 2–80 Zeichen, erlaubt sind Buchstaben, Ziffern und . _ @ -", "error")
            elif not 10 <= len(pw) <= 1024:
                flash("Passwort muss mind. 10 Zeichen haben.", "error")
            elif AdminUser.query.filter_by(username=name).first():
                flash("Benutzer existiert bereits.", "error")
            else:
                role = request.form.get("role", "admin")
                u = AdminUser(username=name)
                u.set_password(pw)
                u.role = role if role in AdminUser.ROLES else "admin"
                if not u.is_full_admin:
                    u.tags = _form_tags()
                db.session.add(u)
                db.session.commit()
                flash(f"Benutzer {name} ({AdminUser.ROLES[u.role]}) angelegt.", "ok")
        elif action == "set_password":
            u = db.session.get(AdminUser, request.form.get("id", type=int))
            pw = request.form.get("new_password") or ""
            if not u or u.id == g.admin.id:
                flash("Das eigene Passwort bitte rechts unter „Eigenes Passwort ändern“ ändern.", "error")
            elif not 10 <= len(pw) <= 1024:
                flash("Das neue Passwort muss mind. 10 Zeichen haben.", "error")
            else:
                u.set_password(pw)  # alle Sitzungen dieses Benutzers werden damit ungültig
                db.session.commit()
                current_app.logger.info("Passwort von %s geändert durch %s", u.username, g.admin.username)
                flash(f"Neues Passwort für {u.username} gesetzt. {u.username} wurde auf allen Geräten abgemeldet.", "ok")
        elif action == "role":
            u = db.session.get(AdminUser, request.form.get("id", type=int))
            role = request.form.get("role")
            if u and u.id != g.admin.id and role in AdminUser.ROLES:
                u.role = role
                db.session.commit()
                flash(f"Rolle von {u.username}: {AdminUser.ROLES[role]}.", "ok")
        elif action == "passkeys_clear":
            u = db.session.get(AdminUser, request.form.get("id", type=int))
            if u and u.passkeys:
                n = len(u.passkeys)
                u.passkeys.clear()
                db.session.commit()
                current_app.logger.info("Passkeys von %s entfernt durch %s", u.username, g.admin.username)
                flash(f"{n} Passkey{'s' if n != 1 else ''} von {u.username} entfernt.", "ok")
        elif action == "tags":
            u = db.session.get(AdminUser, request.form.get("id", type=int))
            if u and not u.is_full_admin:
                u.tags = _form_tags()
                db.session.commit()
                flash(f"Gruppen von {u.username}: " + (", ".join(t.name for t in u.tags) or "keine") +
                      (" – sieht und gibt Stunden dieser Familien frei." if u.tags else
                       " – sieht nur die Tätigkeiten."), "ok")
        elif action == "password":
            pw = request.form.get("password") or ""
            if not g.admin.check_password(request.form.get("old_password") or ""):
                flash("Aktuelles Passwort falsch.", "error")
            elif not 10 <= len(pw) <= 1024:
                flash("Neues Passwort muss mind. 10 Zeichen haben.", "error")
            else:
                g.admin.set_password(pw)
                db.session.commit()
                _start_session(g.admin)  # diese Session bleibt gültig, alle anderen werden abgemeldet
                flash("Passwort geändert. Andere angemeldete Geräte wurden abgemeldet.", "ok")
        elif action == "delete":
            u = db.session.get(AdminUser, request.form.get("id", type=int))
            if u and u.id != g.admin.id:
                db.session.delete(u)
                db.session.commit()
                flash(f"Benutzer {u.username} gelöscht.", "ok")
        return redirect(url_for("admin.users"))
    return render_template("admin/users.html", users=AdminUser.query.order_by(AdminUser.username).all(),
                           roles=AdminUser.ROLES, all_tags=Tag.query.order_by(Tag.name).all())


def _amount_choices():
    """Auswahl "Betrag für Eltern": (Wert, Bezeichnung, ausgewählt?) – Standard ist die Hälfte des Kita-Jahres."""
    from .settings import amount_from, amount_from_choices
    k = the_kita()
    mode = amount_from()
    half = str(len(period_for(k).months) // 2) if k else "6"
    current = "off" if mode == "off" else (half if mode is None else str(mode))
    return [(v, label + (" (Standard: Hälfte des Kita-Jahres)" if v == half else ""), v == current)
            for v, label in amount_from_choices(k.year_start_month if k else 9)]


def _form_tags():
    ids = set(request.form.getlist("tags", type=int))
    return Tag.query.filter(Tag.id.in_(ids)).order_by(Tag.name).all() if ids else []


@bp.route("/konto", methods=["GET", "POST"])
@staff_required
def account():
    """Eigenes Konto (Passwort ändern) – auch für Benutzer mit eingeschränkter Rolle."""
    if request.method == "POST":
        pw = request.form.get("password") or ""
        if not g.admin.check_password(request.form.get("old_password") or ""):
            flash("Aktuelles Passwort falsch.", "error")
        elif not 10 <= len(pw) <= 1024:
            flash("Neues Passwort muss mind. 10 Zeichen haben.", "error")
        else:
            g.admin.set_password(pw)
            db.session.commit()
            _start_session(g.admin)
            flash("Passwort geändert. Andere angemeldete Geräte wurden abgemeldet.", "ok")
        return redirect(url_for("admin.account"))
    return render_template("admin/account.html", passkeys=g.admin.passkeys)
