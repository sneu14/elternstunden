# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Verwaltung der Tätigkeiten – für die Administration und Benutzer mit der Rolle "Tätigkeiten"."""
from flask import abort, flash, g, redirect, render_template, request, url_for

from . import fmt_hours
from .admin import bp, login_required, safe_admin_path, staff_required
from .models import Family, Kita, Tag, Task, db
from .tasks import assign, complete_by_admin, free_summary, release
from .utils import FormError, family_key, parse_date, parse_hours


def _task_from_form(t, form):
    t.title = (form.get("title") or "").strip()[:120]
    if not t.title:
        raise FormError("Bitte einen Titel angeben.")
    t.description = (form.get("description") or "").strip()[:1000] or None
    kid = form.get("kita_id", type=int)
    if kid and not db.session.get(Kita, kid):
        raise FormError("Unbekannte Kita.")
    t.kita_id = kid or None
    t.estimated_hours = parse_hours(form.get("estimated_hours"), required=False, max_value=24)
    t.due_date = parse_date(form.get("due_date"), required=False)
    t.visible_from = parse_date(form.get("visible_from"), required=False)
    if t.visible_from and t.due_date and t.visible_from > t.due_date:
        raise FormError("„Sichtbar ab“ liegt nach dem Datum „zu erledigen bis“.")
    ids = set(form.getlist("tags", type=int))
    t.tags = Tag.query.filter(Tag.id.in_(ids)).order_by(Tag.name).all() if ids else []
    if "family_id" in form and t.status != Task.DONE:
        fid = form.get("family_id", type=int)
        fam = db.session.get(Family, fid) if fid else None
        if fid and not fam:
            raise FormError("Unbekannte Familie.")
        if fam and t.kita_id and fam.kita_id != t.kita_id:
            raise FormError(f"Familie {fam.name} gehört nicht zur gewählten Kita.")
        assign(t, fam)


def _get_editable(tid):
    t = db.get_or_404(Task, tid)
    # erledigte Tätigkeiten sind für die Tätigkeiten-Verwaltung nicht mehr sichtbar
    if t.status == Task.DONE and not g.admin.is_full_admin:
        abort(404)
    return t


def _back(default):
    return redirect(safe_admin_path(request.form.get("back") or request.args.get("back")) or default)


@bp.get("/taetigkeiten")
@staff_required
def tasks():
    kitas = Kita.query.order_by(Kita.name).all()
    tags = Tag.query.order_by(Tag.name).all()
    q = Task.query
    show_done = g.admin.is_full_admin and request.args.get("erledigt") == "1"
    q = q.filter(Task.status == Task.DONE) if show_done else q.filter(Task.status != Task.DONE)
    status = request.args.get("status")
    if status in (Task.OPEN, Task.BOOKED) and not show_done:
        q = q.filter(Task.status == status)
    kita_id = request.args.get("kita", type=int)
    if kita_id:
        q = q.filter((Task.kita_id == kita_id) | Task.kita_id.is_(None))
    tag_id = request.args.get("gruppe", type=int)
    tag = db.session.get(Tag, tag_id) if tag_id else None
    if tag:
        q = q.filter(Task.tags.any(Tag.id == tag.id))
    if show_done:
        items = q.order_by(Task.done_at.desc()).limit(200).all()
    else:
        items = q.order_by(Task.status.desc(), Task.due_date.is_(None), Task.due_date, Task.created_at).all()
    counts = {s: Task.query.filter_by(status=s).count() for s in (Task.OPEN, Task.BOOKED)}
    return render_template("admin/tasks.html", items=items, kitas=kitas, tags=tags, tag=tag, kita_id=kita_id,
                           status=status, show_done=show_done, counts=counts,
                           free=free_summary(kita_id, tag.id if tag else None))


@bp.route("/taetigkeiten/neu", methods=["GET", "POST"])
@staff_required
def task_new():
    t = Task(kita_id=request.args.get("kita", type=int))
    selected = set()
    if request.method == "GET":
        # Vorlage (⧉ bzw. "ähnliche anlegen") füllt nur das Formular vor. Die Gruppen werden bewusst nicht
        # an das neue Objekt gehängt – sonst landet es vorzeitig in der DB-Sitzung.
        src = db.session.get(Task, request.args.get("von", type=int) or 0)
        if src and (src.status != Task.DONE or g.admin.is_full_admin):
            t.title, t.description, t.kita_id = src.title, src.description, src.kita_id
            t.estimated_hours, t.due_date, t.visible_from = src.estimated_hours, src.due_date, src.visible_from
            selected = {tg.id for tg in src.tags}
    if request.method == "POST":
        selected = set(request.form.getlist("tags", type=int))
        try:
            with db.session.no_autoflush:
                _task_from_form(t, request.form)
            t.created_by = g.admin.username
            db.session.add(t)
            db.session.commit()
            flash(f"Tätigkeit „{t.title}“ angelegt" + (f" und Familie {t.family.name} zugeordnet." if t.family else "."), "ok")
            if request.form.get("again"):
                return redirect(url_for("admin.task_new", von=t.id))
            return redirect(url_for("admin.tasks"))
        except FormError as e:
            db.session.rollback()
            flash(str(e), "error")
    return render_template("admin/task_form.html", t=t, selected_tags=selected, **_form_ctx())


def _form_ctx():
    return {"kitas": Kita.query.order_by(Kita.name).all(), "all_tags": Tag.query.order_by(Tag.name).all(),
            "families": sorted(Family.query.filter_by(active=True).join(Kita).all(), key=family_key)}


@bp.route("/taetigkeiten/<int:tid>/bearbeiten", methods=["GET", "POST"])
@staff_required
def task_edit(tid):
    t = _get_editable(tid)
    if request.method == "POST":
        try:
            with db.session.no_autoflush:
                _task_from_form(t, request.form)
            db.session.commit()
            flash("Tätigkeit gespeichert.", "ok")
            return _back(url_for("admin.tasks"))
        except FormError as e:
            db.session.rollback()
            flash(str(e), "error")
    selected = set(request.form.getlist("tags", type=int)) if request.method == "POST" else {tg.id for tg in t.tags}
    return render_template("admin/task_form.html", t=t, selected_tags=selected, **_form_ctx())


@bp.post("/taetigkeiten/<int:tid>/loeschen")
@staff_required
def task_delete(tid):
    t = _get_editable(tid)
    title = t.title
    db.session.delete(t)  # ein bereits erzeugter Stundeneintrag bleibt erhalten
    db.session.commit()
    flash(f"Tätigkeit „{title}“ gelöscht.", "ok")
    return _back(url_for("admin.tasks"))


@bp.post("/taetigkeiten/<int:tid>/buchen")
@login_required  # Stunden buchen ist der Administration vorbehalten
def task_book_hours(tid):
    t = db.get_or_404(Task, tid)
    try:
        e = complete_by_admin(t, request.form.get("work_date"), request.form.get("hours"), request.form.get("note"),
                              g.admin.username)
        flash(f"{fmt_hours(e.hours)} h für Familie {t.family.name} gebucht und freigegeben – „{t.title}“ ist erledigt.", "ok")
    except FormError as ex:
        db.session.rollback()
        flash(str(ex), "error")
    return _back(url_for("admin.tasks"))


@bp.post("/taetigkeiten/<int:tid>/freigeben")
@staff_required
def task_release(tid):
    t = _get_editable(tid)
    if t.status == Task.BOOKED:
        name = t.family.name if t.family else "?"
        release(t)
        flash(f"Buchung durch Familie {name} aufgehoben – „{t.title}“ ist wieder offen.", "ok")
    return _back(url_for("admin.tasks"))
