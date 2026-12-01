# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Verwaltung der festen Tätigkeiten (fester Stundensatz pro Monat, automatische Buchung)."""
from datetime import date

from flask import flash, jsonify, redirect, render_template, request, url_for

from . import fmt_hours
from .admin import bp, login_required
from .fixed import book_fixed, first_of_month, month_label
from .models import Family, FixedAssignment, FixedBooking, FixedTask, WorkEntry, db
from .utils import FormError, family_key, parse_hours


def _from_form(t, form):
    t.title = (form.get("title") or "").strip()[:120]
    if not t.title:
        raise FormError("Bitte einen Titel angeben.")
    t.description = (form.get("description") or "").strip()[:500] or None
    t.hours_per_month = parse_hours(form.get("hours_per_month"), max_value=200)
    t.active = bool(form.get("active"))


def _parse_month(value):
    """'JJJJ-MM' (Eingabefeld type=month) -> 1. des Monats."""
    try:
        y, m = (value or "").split("-")
        return date(int(y), int(m), 1)
    except (ValueError, TypeError):
        raise FormError("Bitte einen gültigen Startmonat wählen.") from None


@bp.get("/feste-taetigkeiten")
@login_required
def fixed_tasks():
    items = FixedTask.query.order_by(FixedTask.active.desc(), FixedTask.title).all()
    monthly = sum(float(t.hours_per_month) * len([a for a in t.assignments if a.family.active])
                  for t in items if t.active)
    return render_template("admin/fixed_tasks.html", items=items, monthly=monthly)


@bp.route("/feste-taetigkeiten/neu", methods=["GET", "POST"])
@login_required
def fixed_task_new():
    t = FixedTask(active=True)
    if request.method == "POST":
        try:
            _from_form(t, request.form)
            db.session.add(t)
            db.session.commit()
            flash(f"Feste Tätigkeit „{t.title}“ angelegt. Jetzt Familien zuordnen.", "ok")
            return redirect(url_for("admin.fixed_task", fid=t.id))
        except FormError as ex:
            db.session.rollback()
            flash(str(ex), "error")
    return render_template("admin/fixed_task.html", t=t, families=[], month=None)


@bp.route("/feste-taetigkeiten/<int:fid>", methods=["GET", "POST"])
@login_required
def fixed_task(fid):
    t = db.get_or_404(FixedTask, fid)
    if request.method == "POST":
        try:
            was_active = t.active
            _from_form(t, request.form)
            db.session.commit()
            n = book_fixed() if t.active and not was_active else 0
            flash(f"Gespeichert.{f' {n} Monatsbuchung(en) angelegt.' if n else ''}", "ok")
            return redirect(url_for("admin.fixed_task", fid=t.id))
        except FormError as ex:
            db.session.rollback()
            flash(str(ex), "error")
    assigned = {a.family_id for a in t.assignments}
    families = sorted((f for f in Family.query.filter_by(active=True).all() if f.id not in assigned), key=family_key)
    bookings = (FixedBooking.query.filter_by(fixed_task_id=t.id)
                .order_by(FixedBooking.month.desc(), FixedBooking.id.desc()).limit(50).all())
    return render_template("admin/fixed_task.html", t=t, families=families, bookings=bookings,
                           month=first_of_month(date.today()), month_label=month_label)


@bp.post("/feste-taetigkeiten/<int:fid>/loeschen")
@login_required
def fixed_task_delete(fid):
    t = db.get_or_404(FixedTask, fid)
    db.session.delete(t)
    db.session.commit()
    flash(f"Feste Tätigkeit „{t.title}“ gelöscht. Bereits gebuchte Stunden bleiben bei den Familien erhalten.", "ok")
    return redirect(url_for("admin.fixed_tasks"))


@bp.post("/feste-taetigkeiten/<int:fid>/zuordnen")
@login_required
def fixed_task_assign(fid):
    t = db.get_or_404(FixedTask, fid)
    try:
        fam = db.session.get(Family, request.form.get("family_id", type=int) or 0)
        if not fam:
            raise FormError("Bitte eine Familie wählen.")
        start = _parse_month(request.form.get("start_month"))
        if FixedAssignment.query.filter_by(fixed_task_id=t.id, family_id=fam.id).first():
            raise FormError(f"{fam.name} ist dieser Tätigkeit bereits zugeordnet.")
        db.session.add(FixedAssignment(fixed_task_id=t.id, family_id=fam.id, start_month=start))
        db.session.commit()
        n = book_fixed(family_id=fam.id) if t.active else 0
        msg = f"{fam.name} zugeordnet ({fmt_hours(t.hours_per_month)} h pro Monat ab {month_label(start)})."
        if n:
            msg += f" {n} Monat{'e' if n != 1 else ''} bereits gebucht."
        flash(msg, "ok")
    except FormError as ex:
        db.session.rollback()
        flash(str(ex), "error")
    return redirect(url_for("admin.fixed_task", fid=t.id))


@bp.post("/feste-taetigkeiten/<int:fid>/zuordnung/<int:aid>/entfernen")
@login_required
def fixed_task_unassign(fid, aid):
    a = db.get_or_404(FixedAssignment, aid)
    if a.fixed_task_id != fid:
        return redirect(url_for("admin.fixed_task", fid=fid))
    name = a.family.name
    db.session.delete(a)
    db.session.commit()
    flash(f"Zuordnung von {name} entfernt. Bereits gebuchte Monate bleiben erhalten.", "ok")
    return redirect(url_for("admin.fixed_task", fid=fid))


@bp.get("/familien/<int:fid>/feste.json")
@login_required
def family_fixed_json(fid):
    """Für die Stundenerfassung: feste Tätigkeiten der Familie, die letzten 5 automatischen Buchungen und die letzten
    5 anderweitig eingetragenen Stunden (Eltern-App, Kita, Import)."""
    f = db.get_or_404(Family, fid)
    fixed = [{"title": a.fixed_task.title, "hours": fmt_hours(a.fixed_task.hours_per_month),
              "since": month_label(a.start_month), "active": a.fixed_task.active,
              "url": url_for("admin.fixed_task", fid=a.fixed_task.id)}
             for a in sorted(f.fixed_assignments, key=lambda a: a.fixed_task.title.lower())]
    recent = WorkEntry.query.filter_by(family_id=f.id).order_by(WorkEntry.work_date.desc(), WorkEntry.id.desc())
    auto = recent.filter(WorkEntry.source == "auto").limit(5).all()
    other = recent.filter(WorkEntry.source != "auto").limit(5).all()

    def row(e):
        return {"date": e.work_date.strftime("%d.%m.%Y"), "hours": fmt_hours(e.hours), "text": e.description,
                "status": e.status, "status_label": e.status_label}
    return jsonify({"name": f.name, "fixed": fixed, "auto": [row(e) for e in auto], "other": [row(e) for e in other]})
