# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Tätigkeiten: anlegen (Admin/Tätigkeiten-Benutzer), übernehmen und erledigen (Familien)."""
from datetime import date

from sqlalchemy import or_

from .models import Tag, Task, db, utcnow
from .utils import FormError


def _published(q):
    """Nur Tätigkeiten, deren "sichtbar ab" erreicht ist (oder die keins haben)."""
    return q.filter(or_(Task.visible_from.is_(None), Task.visible_from <= date.today()))


def _visible_filter(q, family):
    """Einschränkung auf Tätigkeiten, die eine Familie sehen darf (Kita, Gruppen, "sichtbar ab")."""
    q = _published(q).filter(or_(Task.kita_id.is_(None), Task.kita_id == family.kita_id))
    tag_ids = [t.id for t in family.tags]
    no_group = ~Task.tags.any()
    return q.filter(or_(no_group, Task.tags.any(Tag.id.in_(tag_ids))) if tag_ids else no_group)


def open_tasks_query(kita_id=None, tag_id=None):
    """Offene Tätigkeiten, optional für eine Kita (inkl. "alle Kitas") und eine Gruppe (inkl. "ohne Gruppe")."""
    q = Task.query.filter(Task.status == Task.OPEN)
    if kita_id:
        q = q.filter(or_(Task.kita_id.is_(None), Task.kita_id == kita_id))
    if tag_id:
        q = q.filter(or_(~Task.tags.any(), Task.tags.any(Tag.id == tag_id)))
    return q


def free_summary(kita_id=None, tag_id=None, published_only=False):
    """Noch zur freien Verfügung: Anzahl offener Tätigkeiten, Summe der geschätzten Stunden,
    Anzahl ohne Schätzung, davon noch nicht sichtbar (scheduled). Für Aushang/Dashboard nur sichtbare."""
    q = open_tasks_query(kita_id, tag_id)
    items = (_published(q) if published_only else q).all()
    return {"count": len(items), "hours": round(sum(float(t.estimated_hours or 0) for t in items), 2),
            "unestimated": sum(1 for t in items if not t.estimated_hours),
            "scheduled": sum(1 for t in items if t.scheduled)}


def open_tasks_for_poster(kita_id):
    """Offene, bereits sichtbare Tätigkeiten für Aushang und Info-Dashboard."""
    return _order(_published(open_tasks_query(kita_id))).all()


def assign(task, family):
    """Direkte Zuordnung durch die Verwaltung (ohne Gruppenprüfung). family=None gibt die Tätigkeit frei."""
    if task.status == Task.DONE:
        raise FormError("Erledigte Tätigkeiten können nicht mehr zugeordnet werden.")
    if family is None:
        task.status, task.family_id, task.booked_at = Task.OPEN, None, None
    elif task.family_id != family.id or task.status != Task.BOOKED:
        task.status, task.family_id, task.booked_at = Task.BOOKED, family.id, utcnow()


def _order(q):
    return q.order_by(Task.due_date.is_(None), Task.due_date, Task.created_at, Task.id)


def open_tasks_for(family):
    """Offene Tätigkeiten, die die Familie übernehmen kann."""
    return _order(_visible_filter(Task.query.filter(Task.status == Task.OPEN), family)).all()


def booked_tasks_of(family):
    return _order(Task.query.filter(Task.status == Task.BOOKED, Task.family_id == family.id)).all()


def done_tasks_of(family, limit=10):
    return (Task.query.filter(Task.status == Task.DONE, Task.family_id == family.id)
            .order_by(Task.done_at.desc()).limit(limit).all())


def book(task_id, family, max_booked):
    """Übernimmt eine Tätigkeit. Die Aktualisierung ist an "status = offen" gebunden, sodass bei zwei
    gleichzeitigen Klicks nur eine Familie die Tätigkeit bekommt."""
    task = _visible_filter(Task.query.filter(Task.id == task_id), family).first()
    if not task:
        raise FormError("Diese Tätigkeit gibt es nicht (mehr).")
    if task.status != Task.OPEN:
        raise FormError("Diese Tätigkeit wurde gerade von einer anderen Familie übernommen.")
    if Task.query.filter_by(status=Task.BOOKED, family_id=family.id).count() >= max_booked:
        raise FormError(f"Sie haben bereits {max_booked} Tätigkeiten übernommen. Bitte erledigen oder geben Sie "
                        "zuerst eine zurück.")
    n = (Task.query.filter(Task.id == task_id, Task.status == Task.OPEN)
         .update({"status": Task.BOOKED, "family_id": family.id, "booked_at": utcnow()}, synchronize_session=False))
    db.session.commit()
    if n != 1:
        raise FormError("Diese Tätigkeit wurde gerade von einer anderen Familie übernommen.")
    return db.session.get(Task, task_id)


def _own_booked(task_id, family):
    task = Task.query.filter_by(id=task_id, family_id=family.id, status=Task.BOOKED).first()
    if not task:
        raise FormError("Diese Tätigkeit ist nicht (mehr) von Ihnen übernommen.")
    return task


def release(task):
    """Buchung aufheben – die Tätigkeit ist wieder für alle berechtigten Familien sichtbar."""
    task.status, task.family_id, task.booked_at = Task.OPEN, None, None
    db.session.commit()


def release_by_family(task_id, family):
    release(_own_booked(task_id, family))


def complete(task_id, family, work_date, hours, note=None, person=None):
    """Tätigkeit erledigt: legt einen Stundeneintrag (zur Freigabe) an und schließt die Tätigkeit ab."""
    from .family import new_family_entry
    task = _own_booked(task_id, family)
    desc = task.title + (f" – {note.strip()}" if note and note.strip() else "")
    entry = new_family_entry(family, work_date, hours, desc, person)
    db.session.add(entry)
    db.session.flush()
    task.status, task.done_at, task.work_entry_id = Task.DONE, utcnow(), entry.id
    db.session.commit()
    return entry


def complete_by_admin(task, work_date, hours, note, admin_name):
    """Verwaltung bucht eine übernommene Tätigkeit direkt als Stundeneintrag (sofort freigegeben)."""
    from .models import WorkEntry
    from .utils import check_work_date, parse_date, parse_hours
    if task.status != Task.BOOKED or not task.family_id:
        raise FormError("Nur übernommene Tätigkeiten können gebucht werden.")
    now = utcnow()
    entry = WorkEntry(family_id=task.family_id, source="admin", status=WorkEntry.APPROVED,
                      reviewed_at=now, reviewed_by=admin_name,
                      work_date=check_work_date(parse_date(work_date), allow_future_days=31),
                      hours=parse_hours(hours, max_value=24),
                      description=(task.title + (f" – {note.strip()}" if note and note.strip() else ""))[:500])
    db.session.add(entry)
    db.session.flush()
    task.status, task.done_at, task.work_entry_id = Task.DONE, now, entry.id
    db.session.commit()
    return entry


def reopen_for_deleted_family(family_id):
    """Beim Löschen einer Familie: übernommene Tätigkeiten wieder freigeben, erledigte anonymisieren."""
    Task.query.filter_by(family_id=family_id, status=Task.BOOKED).update(
        {"status": Task.OPEN, "family_id": None, "booked_at": None}, synchronize_session=False)
    Task.query.filter_by(family_id=family_id).update({"family_id": None}, synchronize_session=False)
