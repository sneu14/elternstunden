# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Feste Tätigkeiten: automatische Buchung der Monatsstunden am Monatsanfang.

Gebucht wird je Zuordnung und Monat genau einmal (Protokoll FixedBooking), als bereits freigegebener
Eintrag am 1. des Monats (bzw. am Beginn des Kita-Jahres, falls dieses mitten im Monat beginnt).
Voraussetzungen: feste Tätigkeit aktiv, Familie aktiv und im Monat Mitglied, Monat >= Startmonat
der Zuordnung. Nachgeholt werden höchstens die Monate des laufenden Kita-Jahres.
"""
import logging
from datetime import date

from .calc import add_months, period_for
from .models import FixedAssignment, FixedBooking, FixedTask, WorkEntry, db, utcnow
from .utils import now_local

log = logging.getLogger(__name__)
MONTHS_LONG = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
               "Oktober", "November", "Dezember"]


def month_label(m):
    return f"{MONTHS_LONG[m.month - 1]} {m.year}"


def first_of_month(d):
    return date(d.year, d.month, 1)


def _is_member(family, month):
    """Mitglied an mindestens einem Tag des Monats."""
    nxt = add_months(month, 1)
    if family.entry_date and family.entry_date >= nxt:
        return False
    if family.exit_date and family.exit_date < month:
        return False
    return True


def book_fixed(ref=None, family_id=None):
    """Bucht alle fälligen Monatsstunden bis einschließlich des Monats von `ref`. Gibt die Anzahl zurück."""
    ref = ref or now_local().date()  # Monatswechsel nach Ortszeit (Job läuft um 00:05)
    current = first_of_month(ref)
    q = (FixedAssignment.query.join(FixedTask).filter(FixedTask.active.is_(True)))
    if family_id:
        q = q.filter(FixedAssignment.family_id == family_id)
    done = {(b.fixed_task_id, b.family_id, b.month) for b in FixedBooking.query.filter(FixedBooking.month <= current)}
    count = 0
    for a in q.all():
        f, t = a.family, a.fixed_task
        if not f.active:
            continue
        period = period_for(f.kita, ref)
        m = max(first_of_month(a.start_month), first_of_month(period.start))
        while m <= current:
            if (t.id, f.id, m) not in done and _is_member(f, m):
                work_date = max(m, period.start)
                db.session.add(WorkEntry(
                    family_id=f.id, work_date=work_date, hours=t.hours_per_month,
                    description=f"{t.title} (feste Tätigkeit, {month_label(m)})"[:500],
                    status=WorkEntry.APPROVED, source="auto", reviewed_at=utcnow(), reviewed_by="automatisch"))
                db.session.add(FixedBooking(fixed_task_id=t.id, family_id=f.id, month=m, hours=t.hours_per_month))
                done.add((t.id, f.id, m))
                count += 1
            m = add_months(m, 1)
    if count:
        db.session.commit()
        log.info("Feste Tätigkeiten: %s Monatsbuchung(en) angelegt", count)
    return count
