# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Sebastian Neu
"""Berechnung von Soll/Ist-Stunden und Ampelstatus.

Regeln:
* Das Kontingent gilt pro Kita-Jahr. Standard-Beginn ist der 1. des Startmonats der Kita;
  pro Kita-Jahr kann ein abweichender Beginn festgelegt werden (KitaPeriod). Ein Kita-Jahr
  endet am Tag vor dem Beginn des nächsten.
* Das Soll wächst pro abgeschlossenem Kita-Monat (ab Starttag gezählt) um
  Jahreskontingent / Anzahl Kita-Monate (normal 12). Gezählt werden nur Monate, in denen die
  Familie Mitglied war (Stichtag: 15. Tag des Kita-Monats).
  Bei Beginn am 1.9. zeigt die E-Mail am 1. Oktober also das Soll für September.
* Ist = Summe aller *freigegebenen* Einträge im Kita-Jahr.
* Übertrag: Mehrstunden (geleistet + Übertrag - Jahressoll, nur positiv) gehen ins nächste
  Kita-Jahr. Der Übertrag wird pro Familie und Jahr in FamilyYear gespeichert: manuell (Vorrang)
  oder automatisch beim Jahreswechsel festgeschrieben. Ohne gespeicherten Wert wird er live aus dem
  Vorjahr berechnet. Rückstände werden nicht übertragen, sondern über den Betrag abgerechnet.
* Angezeigt wird der Betrag für die bis heute fehlenden Stunden (Soll bis heute - Ist)
  × Stundensatz des Kita-Jahres; am Jahresende ist das der fällige Betrag. Ist für ein Jahr kein Satz
  hinterlegt, gilt der Satz des letzten vorherigen Jahres (sonst 0 €).
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func
from sqlalchemy.orm import selectinload

from .models import Family, FamilyYear, Kita, KitaYear, Tag, WorkEntry, db
from .settings import colors, thresholds

MONTH_NAMES = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]

STATUS = {
    "green": ("Im Plan", "#2e7d32"),
    "neutral": ("Leicht im Rückstand", "#607d8b"),
    "yellow": ("Im Rückstand", "#f9a825"),
    "red": ("Deutlich im Rückstand", "#c62828"),
}


def add_months(d, n):
    """Erster Tag des Monats n Monate nach d."""
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def shift_months(d, n):
    """d um n Monate verschieben, Tag beibehalten (am Monatsende gekürzt, z.B. 31.01. -> 28.02.)."""
    first = add_months(d, n)
    last_day = (add_months(first, 1) - timedelta(days=1)).day
    return first.replace(day=min(d.day, last_day))


@dataclass
class Period:
    """Ein Kita-Jahr: [start, end). end = Beginn des folgenden Kita-Jahres."""
    year: int    # Kita-Jahr 2025/26 -> 2025
    start: date  # inklusiv
    end: date    # exklusiv

    @property
    def label(self):
        if self.start.day == 1 and self.end.day == 1:
            return f"{self.start.strftime('%m/%Y')} – {add_months(self.end, -1).strftime('%m/%Y')}"
        return f"{self.start.strftime('%d.%m.%Y')} – {self.last_day.strftime('%d.%m.%Y')}"

    @property
    def last_day(self):
        return self.end - timedelta(days=1)

    @property
    def start_year(self):
        return self.year

    @property
    def school_year(self):
        return school_year_label(self.year)

    @property
    def is_over(self):
        return date.today() >= self.end

    @property
    def months(self):
        """Kita-Monate als [(beginn, ende_exklusiv)], gezählt ab dem Starttag; der letzte ggf. verkürzt."""
        out, i = [], 0
        while True:
            m_start = shift_months(self.start, i)
            if m_start >= self.end:
                return out
            out.append((m_start, min(shift_months(self.start, i + 1), self.end)))
            i += 1


def school_year_label(year):
    return f"{year}/{(year + 1) % 100:02d}"


def default_start(kita, year):
    return date(year, kita.year_start_month or 9, 1)


def year_start(kita, year):
    """Beginn des Kita-Jahres `year` (abweichender Beginn aus KitaPeriod, sonst Standard)."""
    for p in kita.periods:
        if p.start_year == year:
            return p.start_date
    return default_start(kita, year)


def period_for(kita, ref=None, start_year=None):
    if start_year is None:
        ref = ref or date.today()
        start_year = next((y for y in range(ref.year + 1, ref.year - 3, -1) if year_start(kita, y) <= ref),
                          ref.year - 1)
    return Period(start_year, year_start(kita, start_year), year_start(kita, start_year + 1))


def is_member(family, month):
    """Mitglied, wenn am 15. Tag des Kita-Monats (bzw. dessen letztem Tag) dabei."""
    m_start, m_end = month
    key = min(m_start + timedelta(days=14), m_end - timedelta(days=1))
    if family.entry_date and family.entry_date > key:
        return False
    if family.exit_date and family.exit_date < key:
        return False
    return True


def status_for(deficit):
    t = thresholds()
    if deficit > t["red"]:
        return "red"
    if deficit > t["yellow"]:
        return "yellow"
    if deficit < t["green"]:
        return "green"
    return "neutral"


def rate_for(kita_id, start_year):
    """Betrag pro fehlender Stunde für ein Kita-Jahr (erbt vom letzten vorherigen Jahr)."""
    ky = (KitaYear.query.filter(KitaYear.kita_id == kita_id, KitaYear.start_year <= start_year)
          .order_by(KitaYear.start_year.desc()).first())
    return float(ky.hourly_rate) if ky else 0.0


@dataclass
class FamilyStatus:
    family: Family
    period: Period
    yearly_target: float        # anteiliges Jahressoll
    target_to_date: float       # Soll bis heute (abgeschlossene Monate)
    done: float                 # freigegeben
    pending: float              # noch nicht freigegeben
    months_done: int
    member_months: int = 12
    rate: float = 0.0           # Euro pro fehlender Stunde in diesem Kita-Jahr
    monthly: dict = field(default_factory=dict)  # "YYYY-MM" -> freigegebene Stunden
    carry_in: float = 0.0       # Übertrag aus dem Vorjahr
    carry_source: str = "none"  # none | auto (live berechnet) | stored (festgeschrieben) | manual
    archived: float = 0.0       # davon Stunden, deren Einzel-Einträge gelöscht wurden

    CARRY_LABELS = {"none": "–", "auto": "automatisch (vorläufig)", "stored": "automatisch, festgeschrieben",
                    "manual": "manuell eingetragen"}

    @property
    def carry_label(self):
        return self.CARRY_LABELS.get(self.carry_source, self.carry_source)

    @property
    def total(self):
        """Angerechnete Stunden: geleistet + Übertrag aus dem Vorjahr."""
        return round(self.done + self.carry_in, 2)

    @property
    def carry_out(self):
        """Mehrstunden, die ins nächste Kita-Jahr übertragen werden (bei laufendem Jahr: Stand heute)."""
        return max(0.0, round(self.total - self.yearly_target, 2))

    @property
    def diff(self):
        return round(self.total - self.target_to_date, 2)

    @property
    def deficit(self):
        return -self.diff

    @property
    def remaining_year(self):
        return max(0.0, round(self.yearly_target - self.total, 2))

    @property
    def missing_to_date(self):
        """Fehlende Stunden gegenüber dem Soll bis heute (bisheriger Fortschritt des Kita-Jahres)."""
        return max(0.0, round(self.target_to_date - self.total, 2))

    @property
    def amount_to_date(self):
        """Betrag für die bis heute fehlenden Stunden. Nach Ende des Kita-Jahres = endgültig fälliger Betrag."""
        return round(self.missing_to_date * self.rate, 2)

    @property
    def amount_after_pending(self):
        """Betrag, falls alle eingereichten, noch offenen Stunden freigegeben werden."""
        return round(max(0.0, self.target_to_date - self.total - self.pending) * self.rate, 2)

    @property
    def status(self):
        return status_for(self.deficit)

    @property
    def status_label(self):
        return STATUS[self.status][0]

    @property
    def status_color(self):
        return colors()[self.status]

    @property
    def progress_pct(self):
        if self.yearly_target <= 0:
            return 100
        return min(100, round(100 * self.total / self.yearly_target))


def _hours_by_family_month(family_ids, start, end, status):
    if not family_ids:
        return {}
    month = func.to_char(WorkEntry.work_date, "YYYY-MM") if db.engine.dialect.name == "postgresql" \
        else func.strftime("%Y-%m", WorkEntry.work_date)
    rows = (
        db.session.query(WorkEntry.family_id, month, func.sum(WorkEntry.hours))
        .filter(WorkEntry.family_id.in_(family_ids), WorkEntry.status == status,
                WorkEntry.work_date >= start, WorkEntry.work_date < end)
        .group_by(WorkEntry.family_id, month)
        .all()
    )
    out = {}
    for fid, m, h in rows:
        out.setdefault(fid, {})[m] = float(h or 0)
    return out


def _first_years(families):
    """Frühestes Kita-Jahr je Familie, in dem Daten vorliegen (Einträge oder gespeicherte Jahreswerte)."""
    ids = [f.id for f in families]
    if not ids:
        return {}
    by_id = {f.id: f for f in families}
    first = {}
    for fid, d in (db.session.query(WorkEntry.family_id, func.min(WorkEntry.work_date))
                   .filter(WorkEntry.family_id.in_(ids), WorkEntry.status == WorkEntry.APPROVED)
                   .group_by(WorkEntry.family_id)):
        first[fid] = period_for(by_id[fid].kita, d).year
    for fid, y in (db.session.query(FamilyYear.family_id, func.min(FamilyYear.start_year))
                   .filter(FamilyYear.family_id.in_(ids)).group_by(FamilyYear.family_id)):
        first[fid] = min(first.get(fid, y), y)
    return first


def compute_statuses(families, ref=None, start_year=None, _first=None):
    """Berechnet FamilyStatus für mehrere Familien (wenige Queries pro Kita)."""
    ref = ref or date.today()
    first = _first if _first is not None else _first_years(families)
    by_kita = {}
    for f in families:
        by_kita.setdefault(f.kita_id, []).append(f)

    result = []
    for fams in by_kita.values():
        kita = fams[0].kita
        period = period_for(kita, ref, start_year)
        ids = [f.id for f in fams]
        approved = _hours_by_family_month(ids, period.start, period.end, WorkEntry.APPROVED)
        pending = _hours_by_family_month(ids, period.start, period.end, WorkEntry.PENDING)
        rate = rate_for(kita.id, period.start_year)
        n_months = len(period.months) or 12
        rows = {r.family_id: r for r in FamilyYear.query.filter(FamilyYear.family_id.in_(ids),
                                                                FamilyYear.start_year == period.year)}
        # Übertrag: gespeichert (manuell/festgeschrieben) oder live aus dem Vorjahr berechnen
        carry = {}
        need_prev = []
        for f in fams:
            r = rows.get(f.id)
            if r is not None and r.carry_in is not None:
                carry[f.id] = (float(r.carry_in), "manual" if r.carry_manual else "stored")
            elif f.id in first and first[f.id] < period.year:
                need_prev.append(f)
            else:
                carry[f.id] = (0.0, "none")
        if need_prev:
            for ps in compute_statuses(need_prev, ref, period.year - 1, _first=first):
                carry[ps.family.id] = (ps.carry_out, "auto")
        for f in fams:
            per_month = f.yearly_hours / n_months
            member_months = [m for m in period.months if is_member(f, m)]
            done_months = [m for m in member_months if m[1] <= ref]  # abgeschlossene Kita-Monate
            monthly = approved.get(f.id, {})
            archived = float(rows[f.id].archived_done) if f.id in rows and rows[f.id].archived_done is not None else 0.0
            c_in, c_src = carry[f.id]
            result.append(FamilyStatus(
                family=f, period=period,
                yearly_target=round(per_month * len(member_months), 2),
                target_to_date=round(per_month * len(done_months), 2),
                done=round(sum(monthly.values()) + archived, 2),
                archived=archived, carry_in=round(c_in, 2), carry_source=c_src,
                pending=round(sum(pending.get(f.id, {}).values()), 2),
                months_done=len(done_months),
                member_months=len(member_months),
                rate=rate,
                monthly=monthly,
            ))
    result.sort(key=lambda s: (s.family.kita.name, s.family.name.lower()))
    return result


def compute_status(family, ref=None, start_year=None):
    return compute_statuses([family], ref, start_year)[0]


def monthly_series(statuses, ref=None):
    """Soll/Ist-Kurve über alle übergebenen Familien (für das Dashboard), nach Kalendermonaten.
    Das Soll eines Kita-Monats wird dem Kalendermonat zugeordnet, in dem er beginnt."""
    ref = ref or date.today()
    cutoff = date(ref.year, ref.month, 1)
    per_month = {}  # "YYYY-MM" -> [soll, ist]
    for s in statuses:
        per = s.family.yearly_hours / (len(s.period.months) or 12)
        for m in s.period.months:
            slot = per_month.setdefault(m[0].strftime("%Y-%m"), [0.0, 0.0])
            if is_member(s.family, m):
                slot[0] += per
        for key, hours in s.monthly.items():
            per_month.setdefault(key, [0.0, 0.0])[1] += hours
    labels, soll, ist, soll_cum, ist_cum = [], [], [], [], []
    cs, ci = 0.0, sum(s.carry_in + s.archived for s in statuses)  # Übertrag und archivierte Stunden als Startwert
    for key in sorted(per_month):
        so, i = per_month[key]
        m = date(int(key[:4]), int(key[5:7]), 1)
        cs += so
        ci += i
        labels.append(f"{MONTH_NAMES[m.month - 1]} {m.strftime('%y')}")
        soll.append(round(so, 2))
        ist.append(round(i, 2))
        soll_cum.append(round(cs, 2))
        # Ist-Kurve nur bis zum aktuellen Monat zeichnen
        ist_cum.append(round(ci, 2) if m <= cutoff else None)
    return {"labels": labels, "soll": soll, "ist": ist, "soll_cum": soll_cum, "ist_cum": ist_cum}


def families_for_year(kita_id=None, start_year=None, include_inactive=False, tag_id=None):
    """Familien für eine Kita-Jahres-Ansicht.
    Aktuelles Jahr: aktive Familien (optional auch inaktive). Frühere/künftige Jahre: alle Familien,
    die in dem Jahr Mitglied waren oder Stunden erfasst haben – auch wenn sie inzwischen inaktiv sind."""
    q = Family.query.join(Kita).options(selectinload(Family.tags))
    if kita_id:
        q = q.filter(Family.kita_id == kita_id)
    if tag_id:
        q = q.filter(Family.tags.any(Tag.id == tag_id))
    fams = q.order_by(Kita.name, Family.name).all()
    current = start_year is None or start_year in {period_for(k).year for k in {f.kita for f in fams}}
    if current and not include_inactive:
        fams = [f for f in fams if f.active]
    statuses = compute_statuses(fams, start_year=start_year)
    if not current:
        statuses = [s for s in statuses if s.member_months or s.done or s.pending or s.carry_in]
    return statuses


def available_years(kita_id=None):
    """Auswählbare Kita-Jahre: vom frühesten Eintrag bis zum aktuellen Jahr (+ nächstes Jahr)."""
    kitas = [db.session.get(Kita, kita_id)] if kita_id else Kita.query.all()
    kitas = [k for k in kitas if k]
    if not kitas:
        return []
    cur = max(period_for(k).year for k in kitas)
    q = db.session.query(func.min(WorkEntry.work_date))
    if kita_id:
        q = q.join(Family).filter(Family.kita_id == kita_id)
    first = q.scalar()
    oldest = min((period_for(k, first).year for k in kitas), default=cur) if first else cur - 1
    oldest = min(oldest, cur - 1, *[p.start_year for k in kitas for p in k.periods])
    return list(range(cur + 1, max(oldest, cur - 15) - 1, -1))


def active_families(kita_id=None):
    q = Family.query.join(Kita).filter(Family.active.is_(True))
    if kita_id:
        q = q.filter(Family.kita_id == kita_id)
    return q.order_by(Kita.name, Family.name).all()


# ---------------------------------------------------------------- Übertrag festschreiben / Jahre bereinigen

def freeze_carry(kita, year, ref=None):
    """Schreibt den automatisch berechneten Übertrag ins Kita-Jahr `year` für alle Familien der Kita fest.
    Manuelle Werte bleiben unverändert. Rückgabe: Anzahl gespeicherter Werte."""
    n = 0
    for s in compute_statuses(Family.query.filter_by(kita_id=kita.id).all(), ref, year):
        if s.carry_source != "auto":
            continue
        row = FamilyYear.query.filter_by(family_id=s.family.id, start_year=year).first() \
            or FamilyYear(family_id=s.family.id, start_year=year)
        row.carry_in, row.carry_manual = s.carry_in, False
        db.session.add(row)
        n += 1
    db.session.commit()
    return n


def freeze_all(ref=None):
    """Täglich (Scheduler): für jede Kita den Übertrag ins aktuelle Kita-Jahr festschreiben –
    das Vorjahr ist dann abgeschlossen."""
    ref = ref or date.today()
    return sum(freeze_carry(k, period_for(k, ref).year, ref) for k in Kita.query.all())


def purge_year(kita, year, ref=None):
    """Löscht die Einzel-Einträge eines abgeschlossenen Kita-Jahres. Vorher werden die Summe der
    freigegebenen Stunden (archived_done) und die Überträge in dieses und das Folgejahr festgeschrieben,
    damit alle Jahre korrekt bleiben. Rückgabe: Anzahl gelöschter Einträge."""
    ref = ref or date.today()
    period = period_for(kita, start_year=year)
    if period.end > ref:
        raise ValueError("Nur abgeschlossene Kita-Jahre können bereinigt werden.")
    freeze_carry(kita, year, ref)
    freeze_carry(kita, year + 1, ref)
    fams = Family.query.filter_by(kita_id=kita.id).all()
    for s in compute_statuses(fams, ref, year):
        if not s.done:
            continue
        row = FamilyYear.query.filter_by(family_id=s.family.id, start_year=year).first() \
            or FamilyYear(family_id=s.family.id, start_year=year)
        row.archived_done = s.done  # enthält bereits früher archivierte Stunden
        db.session.add(row)
    n = (WorkEntry.query.filter(WorkEntry.family_id.in_([f.id for f in fams]),
                                WorkEntry.work_date >= period.start, WorkEntry.work_date < period.end)
         .delete(synchronize_session=False))
    db.session.commit()
    return n
