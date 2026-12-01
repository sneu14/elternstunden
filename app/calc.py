# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Berechnung von Soll/Ist-Stunden und Ampelstatus.

Regeln:
* Das Kontingent gilt pro Kita-Jahr. Standard-Beginn ist der 1. des Startmonats der Kita;
  pro Kita-Jahr kann ein abweichender Beginn festgelegt werden (KitaPeriod). Ein Kita-Jahr
  endet am Tag vor dem Beginn des nächsten.
* Das Soll wächst tagesgenau: pro vergangenem Tag um Jahreskontingent / Tage des Kita-Jahres.
  Gezählt werden nur Tage, an denen die Familie Mitglied war (Ein- und Austrittstag zählen mit).
  Das Soll bis heute enthält alle Tage bis einschließlich gestern; bei Beginn am 1.9. zeigt
  die E-Mail am 1. Oktober also das Soll für September.
* Ist = Summe aller *freigegebenen* Einträge im Kita-Jahr.
* Übertrag: Mehrstunden (geleistet + Übertrag - Jahressoll, nur positiv) gehen ins nächste
  Kita-Jahr – aber erst, wenn der Jahresabschluss des Vorjahres manuell durchgeführt wurde
  (close_year). Gespeichert wird pro Familie und Jahr in FamilyYear: manuell (Vorrang) oder aus dem
  Jahresabschluss. Rückstände werden nicht übertragen, sondern über den Betrag abgerechnet.
* Angezeigt wird der Betrag für die bis heute fehlenden Stunden (Soll bis heute - Ist)
  × Stundensatz des Kita-Jahres; am Jahresende ist das der fällige Betrag. Ist für ein Jahr kein Satz
  hinterlegt, gilt der Satz des letzten vorherigen Jahres (sonst 0 €).
"""
import math
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func
from sqlalchemy.orm import selectinload

from .models import Family, FamilyYear, Kita, KitaClosing, KitaYear, Setting, Tag, WorkEntry, db, the_kita, utcnow
from .settings import colors, thresholds
from .utils import family_key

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
    def half(self):
        """Erster Tag der zweiten Hälfte des Kita-Jahres (bei 12 Monaten ab 1.9.: der 1.3.)."""
        n = len(self.months)
        return shift_months(self.start, n // 2) if n % 2 == 0 else self.start + (self.end - self.start) // 2

    @property
    def past_half(self):
        return date.today() >= self.half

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


def member_span(family, period):
    """Mitgliedschaft innerhalb des Kita-Jahres als (beginn, ende_exklusiv); Ein- und Austrittstag zählen mit.
    None, wenn die Familie in diesem Kita-Jahr an keinem Tag dabei ist."""
    start = max(period.start, family.entry_date) if family.entry_date else period.start
    end = min(period.end, family.exit_date + timedelta(days=1)) if family.exit_date else period.end
    return (start, end) if start < end else None


def overlap_days(span, start, end):
    """Anzahl Tage, die span mit [start, end) gemeinsam hat."""
    if not span:
        return 0
    return max(0, (min(span[1], end) - max(span[0], start)).days)


def status_for(deficit):
    t = thresholds()
    if deficit > t["red"]:
        return "red"
    if deficit > t["yellow"]:
        return "yellow"
    if deficit <= t["green"]:  # grün auch genau auf der Grenze
        return "green"
    return "neutral"


def rate_for(kita_id, start_year):
    """Betrag pro fehlender Stunde für ein Kita-Jahr (erbt vom letzten vorherigen Jahr)."""
    ky = (KitaYear.query.filter(KitaYear.kita_id == kita_id, KitaYear.start_year <= start_year)
          .order_by(KitaYear.start_year.desc()).first())
    return float(ky.hourly_rate) if ky else 0.0


AMOUNT_MIN_DEFICIT = 1.0  # Betrag erst anzeigen, wenn eine Familie mehr als so viele Stunden hinter dem Soll ist


def ceil_hours(v):
    """Auf volle Stunden aufrunden (Rundungsreste wie 2.0000001 zählen nicht)."""
    return float(math.ceil(round(v, 2) - 1e-9)) if v > 0 else 0.0


@dataclass
class FamilyStatus:
    family: Family
    period: Period
    yearly_target: float        # anteiliges Jahressoll
    target_to_date: float       # Soll bis heute (tagesgenau, alle Tage bis einschließlich gestern)
    done: float                 # freigegeben
    pending: float              # noch nicht freigegeben
    soll_until: date = None     # letzter Tag, der im Soll bis heute enthalten ist (None: noch keiner)
    member_days: int = 365
    rate: float = 0.0           # Euro pro fehlender Stunde in diesem Kita-Jahr
    monthly: dict = field(default_factory=dict)  # "YYYY-MM" -> freigegebene Stunden
    carry_in: float = 0.0       # Übertrag aus dem Vorjahr
    carry_source: str = "none"  # none | closing (aus Jahresabschluss) | manual
    archived: float = 0.0       # davon Stunden, deren Einzel-Einträge gelöscht wurden
    carry_limit: float = 0.0    # Rückstand, der höchstens ins nächste Kita-Jahr übertragen werden darf
    carried_next: float = None  # tatsächlich ins Folgejahr übertragener Rückstand (gespeichert); None = noch offen

    CARRY_LABELS = {"none": "–", "closing": "aus Jahresabschluss", "manual": "manuell eingetragen"}

    @property
    def carry_label(self):
        return self.CARRY_LABELS.get(self.carry_source, self.carry_source)

    @property
    def total(self):
        """Angerechnete Stunden: geleistet + Übertrag aus dem Vorjahr."""
        return round(self.done + self.carry_in, 2)

    @property
    def net_yearly_target(self):
        """Jahressoll abzüglich Übertrag aus dem Vorjahr = in diesem Kita-Jahr noch zu leistende Stunden."""
        return max(0.0, round(self.yearly_target - self.carry_in, 2))

    @property
    def net_factor(self):
        """Anteil des Solls, der nach Abzug des Übertrags tatsächlich zu leisten ist (gleichmäßig verteilt)."""
        return self.net_yearly_target / self.yearly_target if self.yearly_target else 0.0

    @property
    def net_target_to_date(self):
        return round(self.target_to_date * self.net_factor, 2)

    @property
    def carry_out(self):
        """Mehrstunden über dem Jahressoll – werden beim Jahresabschluss ins nächste Kita-Jahr übertragen
        (bei laufendem Jahr: Stand heute)."""
        return max(0.0, round(self.total - self.yearly_target, 2))

    @property
    def stays_next_year(self):
        """Familie ist auch im nächsten Kita-Jahr dabei (aktiv und nicht zum Ende dieses Jahres ausgeschieden)."""
        f = self.family
        return bool(f.active) and not (f.exit_date and f.exit_date < self.period.end)

    @property
    def deficit_limit(self):
        """Automatisch übertragbarer Rückstand: Grenze der Kita, 0 bei Familien, die ausscheiden."""
        return self.carry_limit if self.stays_next_year else 0.0

    @property
    def _carry_cap(self):
        return self.deficit_limit if self.carried_next is None else self.carried_next

    @property
    def deficit_carry_booked(self):
        """Der Übertrag ins Folgejahr ist bereits gebucht (Jahresabschluss oder von Hand)."""
        return self.carried_next is not None

    @property
    def deficit_carry(self):
        """Rückstand (Stunden, positiv), der ins nächste Kita-Jahr übertragen wird bzw. werden kann und deshalb nicht
        abgerechnet wird: der gebuchte negative Übertrag im Folgejahr, sonst bis zur Grenze der Kita – außer die
        Familie scheidet zum Ende des Kita-Jahres aus (dann voller Betrag)."""
        cap = self._carry_cap
        return round(min(max(0.0, cap), self.missing_to_date), 2)

    @property
    def carry_result(self):
        """Übertrag, den ein Jahresabschluss bildet: Mehrstunden (positiv) oder Rückstand bis zur Grenze (negativ)."""
        if self.carry_out:
            return self.carry_out
        return -round(min(self.deficit_limit, self.missing_to_date), 2) or 0.0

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
    def target_rounded(self):
        """Soll bis heute auf volle Stunden aufgerundet – Anzeige für Eltern (App, Aushang, Info-Dashboard)."""
        return ceil_hours(self.target_to_date)

    @property
    def diff_rounded(self):
        return round(self.total - self.target_rounded, 2)

    @property
    def show_amount(self):
        """Betrag für Eltern anzeigen (Eltern-App, Status-Mail, Ausdruck). Einstellung "Betrag für Eltern":
        aus = nie; sonst im laufenden Jahr erst ab dem eingestellten Monat (Standard: Hälfte des Kita-Jahres) und
        bei mehr als AMOUNT_MIN_DEFICIT Stunden Rückstand, nach Ende des Kita-Jahres immer (endgültiger Betrag)."""
        from .settings import amount_from
        mode = amount_from()
        if not self.rate or mode == "off":
            return False
        if self.period.is_over:
            return True
        started = self.period.past_half if mode is None else date.today() >= shift_months(self.period.start, mode)
        return started and self.deficit > AMOUNT_MIN_DEFICIT and self.amount_to_date > 0

    @property
    def missing_to_date(self):
        """Fehlende Stunden gegenüber dem Soll bis heute (bisheriger Fortschritt des Kita-Jahres)."""
        return max(0.0, round(self.target_to_date - self.total, 2))

    @property
    def billable_missing(self):
        """Fehlende Stunden, die abgerechnet werden (ohne den ins nächste Jahr übertragenen Rückstand)."""
        return round(self.missing_to_date - self.deficit_carry, 2)

    @property
    def amount_to_date(self):
        """Betrag für die bis heute fehlenden Stunden. Nach Ende des Kita-Jahres = endgültig fälliger Betrag."""
        return round(self.billable_missing * self.rate, 2)

    @property
    def amount_after_pending(self):
        """Betrag, falls alle eingereichten, noch offenen Stunden freigegeben werden."""
        missing = max(0.0, self.target_to_date - self.total - self.pending)
        cap = self._carry_cap
        return round(max(0.0, missing - min(max(0.0, cap), missing)) * self.rate, 2)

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


def compute_statuses(families, ref=None, start_year=None):
    """Berechnet FamilyStatus für mehrere Familien (wenige Queries pro Kita)."""
    ref = ref or date.today()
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
        period_days = (period.end - period.start).days or 365
        rows = {r.family_id: r for r in FamilyYear.query.filter(FamilyYear.family_id.in_(ids),
                                                                FamilyYear.start_year == period.year)}
        # Übertrag ins Folgejahr: gespeicherter Rückstand zählt nicht zum Betrag dieses Jahres
        next_rows = {r.family_id: r for r in FamilyYear.query.filter(FamilyYear.family_id.in_(ids),
                                                                     FamilyYear.start_year == period.year + 1)}
        closed = closing_for(kita.id, period.year) is not None
        limit = kita.carry_limit
        # Übertrag: nur gespeicherte Werte zählen (manuell oder aus dem Jahresabschluss des Vorjahres)
        carry = {}
        for f in fams:
            r = rows.get(f.id)
            if r is not None and r.carry_in is not None:
                carry[f.id] = (float(r.carry_in), "manual" if r.carry_manual else "closing")
            else:
                carry[f.id] = (0.0, "none")
        for f in fams:
            # Soll tagesgenau: Jahreskontingent gleichmäßig auf die Tage des Kita-Jahres verteilt;
            # zum Soll bis heute zählen alle vergangenen Tage (bis einschließlich gestern)
            per_day = f.yearly_hours / period_days
            span = member_span(f, period)
            member_days = overlap_days(span, period.start, period.end)
            days_done = overlap_days(span, period.start, min(ref, period.end))
            last = min(ref, period.end) - timedelta(days=1)
            monthly = approved.get(f.id, {})
            archived = float(rows[f.id].archived_done) if f.id in rows and rows[f.id].archived_done is not None else 0.0
            c_in, c_src = carry[f.id]
            nr = next_rows.get(f.id)
            if nr is not None and nr.carry_in is not None:
                carried_next = max(0.0, -float(nr.carry_in))
            else:
                carried_next = 0.0 if closed or (nr is not None and nr.carry_manual) else None
            result.append(FamilyStatus(
                family=f, period=period,
                yearly_target=round(per_day * member_days, 2),
                target_to_date=round(per_day * days_done, 2),
                soll_until=last if last >= period.start else None,
                done=round(sum(monthly.values()) + archived, 2),
                archived=archived, carry_in=round(c_in, 2), carry_source=c_src,
                pending=round(sum(pending.get(f.id, {}).values()), 2),
                member_days=member_days,
                rate=rate,
                monthly=monthly,
                carry_limit=limit,
                carried_next=carried_next,
            ))
    result.sort(key=lambda s: family_key(s.family))
    return result


def compute_status(family, ref=None, start_year=None):
    return compute_statuses([family], ref, start_year)[0]


def ahead_summary(statuses):
    """Familien über ihrem Soll bis heute: Anzahl und Summe der Stunden darüber – ohne Überträge
    (geleistet in diesem Kita-Jahr gegenüber dem um den Übertrag gekürzten Soll), wie die übrigen Kennzahlen."""
    ahead = [round(s.done - s.net_target_to_date, 2) for s in statuses]
    ahead = [a for a in ahead if a > 0]
    return {"count": len(ahead), "hours": round(sum(ahead), 2)}


def monthly_series(statuses, ref=None, net=False):
    """Soll/Ist-Kurve über alle übergebenen Familien (für das Dashboard), nach Kalendermonaten.
    Das Soll ist tagesgenau auf die Kalendermonate verteilt.
    Stunden bereinigter Jahre ohne Einzel-Einträge werden dem ersten Monat des Kita-Jahres gutgeschrieben.
    net=False: Überträge aus dem Vorjahr zählen im ersten Monat zum Ist (eigene Reihe "carry").
    net=True: Ist ohne Überträge; das Soll ist je Familie um ihren Übertrag gekürzt und gleichmäßig verteilt.
    "current" ist der Index des laufenden (noch nicht abgeschlossenen) Kalendermonats oder None.
    "ist_ahead"/"ist_ahead_cum": davon die Stunden über dem Soll – je Familie der heutige Überschuss,
    zugerechnet ihren zuletzt geleisteten Stunden (Summe = Kennzahl "über dem Soll")."""
    ref = ref or date.today()
    cutoff = date(ref.year, ref.month, 1)
    per_month = {}  # "YYYY-MM" -> [soll, ist, soll der vergangenen Tage, davon Stunden über dem Soll]
    ahead_archived = 0.0
    for s in statuses:
        p = s.period
        per_day = s.family.yearly_hours / ((p.end - p.start).days or 365) * (s.net_factor if net else 1)
        span = member_span(s.family, p)
        # Stunden über dem Soll bis heute (wie ahead_summary; ohne net mit Übertrag). Sie werden den zuletzt
        # geleisteten Stunden der Familie zugerechnet – so ergibt die Summe genau den heutigen Überschuss.
        surplus = max(0.0, round(s.done - s.net_target_to_date, 2) if net else s.diff)
        for key in sorted(s.monthly, reverse=True):
            if surplus <= 0:
                break
            part = min(surplus, s.monthly[key])
            per_month.setdefault(key, [0.0, 0.0, 0.0, 0.0])[3] += part
            surplus -= part
        ahead_archived += min(surplus, s.archived)  # Rest aus bereinigten Einträgen (erster Monat)
        m = date(p.start.year, p.start.month, 1)
        while m < p.end:
            nxt = add_months(m, 1)
            lo, hi = max(m, p.start), min(nxt, p.end)
            slot = per_month.setdefault(m.strftime("%Y-%m"), [0.0, 0.0, 0.0, 0.0])
            slot[0] += per_day * overlap_days(span, lo, hi)
            slot[2] += per_day * overlap_days(span, lo, min(hi, ref))
            m = nxt
        for key, hours in s.monthly.items():
            per_month.setdefault(key, [0.0, 0.0, 0.0, 0.0])[1] += hours
    labels, soll, ist, soll_cum, ist_cum, carry, carry_cum = [], [], [], [], [], [], []
    carry_total = round(sum(s.carry_in for s in statuses), 2) if not net else 0.0
    archived_total = round(sum(s.archived for s in statuses), 2)
    cs, cs_done, ci = 0.0, 0.0, carry_total + archived_total
    ca = ahead_archived
    ist_ahead, ist_ahead_cum = [], []
    current = None
    for idx, key in enumerate(sorted(per_month)):
        so, i, so_done, ia = per_month[key]
        m = date(int(key[:4]), int(key[5:7]), 1)
        cs += so
        cs_done += so_done
        ci += i
        ca += ia
        ist_ahead.append(round(ia + (ahead_archived if idx == 0 else 0), 2))
        ist_ahead_cum.append(round(ca, 2) if m <= cutoff else None)
        if m == cutoff:
            current = idx
        labels.append(f"{MONTH_NAMES[m.month - 1]} {m.strftime('%y')}")
        soll.append(round(so, 2))
        ist.append(round(i + (archived_total if idx == 0 else 0), 2))
        carry.append(carry_total if idx == 0 else 0)
        carry_cum.append(carry_total if m <= cutoff else None)
        # Bis heute zählen nur vergangene Tage zum Soll (wie "Soll bis heute"), damit der letzte Ist-Punkt
        # mit der Differenz der Kennzahlen übereinstimmt; danach der volle Plan bis Monatsende.
        soll_cum.append(round(cs_done if m <= cutoff else cs, 2))
        # Ist-Kurve nur bis zum aktuellen Monat zeichnen
        ist_cum.append(round(ci, 2) if m <= cutoff else None)
    out = {"labels": labels, "soll": soll, "ist": ist, "soll_cum": soll_cum, "ist_cum": ist_cum,
           "carry": carry, "carry_cum": carry_cum, "carry_total": carry_total, "current": current,
           "proj": [None] * len(labels), "proj_base": [None] * len(labels), "forecast": None, "forecast_pct": None,
           # davon Stunden über dem Soll (Überschuss der Familien, zuletzt geleistete Stunden)
           "ist_ahead": ist_ahead, "ist_ahead_cum": ist_ahead_cum, "ahead_total": round(ca, 2),
           # Untergrenze des grünen Bandes im Verlauf (geleistet ohne die Stunden über dem Soll)
           "ist_base_cum": [None if v is None else round(v - a, 2) for v, a in zip(ist_cum, ist_ahead_cum)],
           "ahead_share": round(100 * ca / (ci - carry_total)) if ci - carry_total > 0 else 0}
    if net and statuses and current is not None:
        _forecast(out, statuses[0].period, ref, cs)
    if net and statuses:
        _daily(out, statuses, ref, net)
    return out


FORECAST_MIN_DAYS = 14  # vorher ist das Tempo zu zufällig für eine Hochrechnung


def _forecast(out, period, ref, soll_total):
    """Hochrechnung zum Ende des Kita-Jahres: bisheriges Tempo (Ist ÷ vergangene Tage einschließlich heute)
    linear fortgeschrieben. Die Linie beginnt beim Ist des laufenden Monats und endet am Jahresende."""
    elapsed = (min(ref + timedelta(days=1), period.end) - period.start).days
    if elapsed < FORECAST_MIN_DAYS:
        return
    i0 = out["current"]
    # gleiche Fortschreibung für die Stunden ohne den Überschuss (Untergrenze des grünen Bandes)
    lines = [("proj", "ist_cum")] + ([("proj_base", "ist_base_cum")] if out.get("ahead_total") else [])
    for target, source in lines:
        out[target] = [None] * len(out["labels"])
        rate_l = out[source][i0] / elapsed
        for idx in range(i0, len(out["labels"])):
            if idx == i0:
                out[target][idx] = out[source][idx]
                continue
            m = add_months(date(period.start.year, period.start.month, 1), idx)
            out[target][idx] = round(rate_l * (min(add_months(m, 1), period.end) - period.start).days, 2)
    rate = out["ist_cum"][i0] / elapsed
    total_days = (period.end - period.start).days
    out["forecast"] = round(rate * total_days, 2)
    out["forecast_pct"] = round(100 * out["forecast"] / soll_total) if soll_total else None


def _hours_by_family_day(family_ids, start, end):
    """Freigegebene Stunden je Familie und Tag: {family_id: {Tag-Index ab start: Stunden}}."""
    if not family_ids:
        return {}
    rows = (db.session.query(WorkEntry.family_id, WorkEntry.work_date, func.sum(WorkEntry.hours))
            .filter(WorkEntry.family_id.in_(family_ids), WorkEntry.status == WorkEntry.APPROVED,
                    WorkEntry.work_date >= start, WorkEntry.work_date < end)
            .group_by(WorkEntry.family_id, WorkEntry.work_date).all())
    out = {}
    for fid, d, h in rows:
        out.setdefault(fid, {})[(d - start).days] = float(h or 0)
    return out


def _daily(out, statuses, ref, net):
    """Tageswerte für den kumulierten Verlauf (Achse trotzdem nur mit Monaten beschriftet): Index i = Tag
    start+i. Soll = Soll der Tage davor (bei heute also genau "Soll bis heute"), Ist = Einträge bis
    einschließlich Tag i. Grünes Band, Untergrenze und Hochrechnungen wie in der Monatsreihe."""
    p = statuses[0].period
    start, n = p.start, (p.end - p.start).days
    soll_inc = [0.0] * n
    for s in statuses:
        per_day = s.family.yearly_hours / (n or 365) * (s.net_factor if net else 1)
        span = member_span(s.family, s.period)
        if span:
            for d in range(max(0, (span[0] - start).days), min(n, (span[1] - start).days)):
                soll_inc[d] += per_day
    soll_d, acc = [0.0], 0.0
    for v in soll_inc:
        acc += v
        soll_d.append(round(acc, 2))

    t = min((ref - start).days, n - 1)  # letzter Tag mit Ist-Werten (heute bzw. letzter Tag des Jahres)
    days = _hours_by_family_day([s.family.id for s in statuses], start, p.end)
    hours_day, ahead_day = [0.0] * n, [0.0] * n
    ahead0 = 0.0
    for s in statuses:
        fam_days = days.get(s.family.id, {})
        for d, h in fam_days.items():
            hours_day[d] += h
        # Überschuss den zuletzt geleisteten Stunden zurechnen (wie in der Monatsreihe)
        surplus = max(0.0, round(s.done - s.net_target_to_date, 2) if net else s.diff)
        for d in sorted(fam_days, reverse=True):
            if surplus <= 0:
                break
            part = min(surplus, fam_days[d])
            ahead_day[d] += part
            surplus -= part
        ahead0 += min(surplus, s.archived)
    base0 = sum(s.archived for s in statuses) + (0 if net else sum(s.carry_in for s in statuses))
    ist_d, base_d = [None] * (n + 1), [None] * (n + 1)
    ci, ca = base0, ahead0
    for i in range(0, t + 1):
        ci += hours_day[i]
        ca += ahead_day[i]
        ist_d[i] = round(ci, 2)
        base_d[i] = round(ci - ca, 2)

    proj_d, proj_base_d = [None] * (n + 1), [None] * (n + 1)
    if out.get("forecast") is not None and t >= 0:
        proj_d[t], proj_d[n] = ist_d[t], out["proj"][-1]
        if out.get("ahead_total"):
            proj_base_d[t], proj_base_d[n] = base_d[t], out["proj_base"][-1]

    ticks, m = [], date(start.year, start.month, 1)
    while m < p.end:
        if m >= start or not ticks:
            ticks.append([max(0, (m - start).days), f"{MONTH_NAMES[m.month - 1]} {m.strftime('%y')}"])
        m = add_months(m, 1)
    out["daily"] = {
        "labels": [(start + timedelta(days=i)).strftime("%d.%m.%y") for i in range(n + 1)],
        "ticks": ticks, "today": t if t >= 0 else None,
        "soll": soll_d, "ist": ist_d, "base": base_d if out.get("ahead_total") else [None] * (n + 1),
        "proj": proj_d, "proj_base": proj_base_d,
    }


def families_for_year(start_year=None, include_inactive=False, tag_id=None):
    """Familien für eine Kita-Jahres-Ansicht.
    Aktuelles Jahr: aktive Familien (optional auch inaktive). Frühere/künftige Jahre: alle Familien,
    die in dem Jahr Mitglied waren oder Stunden erfasst haben – auch wenn sie inzwischen inaktiv sind."""
    q = Family.query.join(Kita).options(selectinload(Family.tags))
    if tag_id:
        q = q.filter(Family.tags.any(Tag.id == tag_id))
    fams = sorted(q.all(), key=family_key)
    current = start_year is None or start_year in {period_for(k).year for k in {f.kita for f in fams}}
    if current and not include_inactive:
        fams = [f for f in fams if f.active]
    statuses = compute_statuses(fams, start_year=start_year)
    if not current:
        statuses = [s for s in statuses if s.member_days or s.done or s.pending or s.carry_in]
    return statuses


FIRST_YEAR_KEY = "FIRST_KITA_YEAR"


def _entry_year():
    """Kita-Jahr des frühesten Stundeneintrags (None ohne Einträge)."""
    first = db.session.query(func.min(WorkEntry.work_date)).scalar()
    k = the_kita()
    return period_for(k, first).year if first and k else None


def stored_first_year():
    row = db.session.get(Setting, FIRST_YEAR_KEY)
    try:
        return int(row.value) if row and row.value else None
    except ValueError:
        return None


def first_year():
    """Erstes Kita-Jahr der Anwendung: frühere Jahre werden nirgends angezeigt (keine Jahresauswahl, keine
    Zeilen, kein ausstehender Jahresabschluss). Festgehalten beim ersten Start (ensure_first_year); ältere
    Einträge (z.B. per CSV-Import) erweitern den Zeitraum automatisch."""
    k = the_kita()
    cur = period_for(k).year if k else date.today().year
    y = stored_first_year() or cur
    entry = _entry_year()
    return min(y, entry) if entry else y


def ensure_first_year():
    """Beim Start: erstes Kita-Jahr festhalten, falls noch nicht geschehen (aktuelles Jahr bzw. frühester Eintrag)."""
    if stored_first_year() is None and Kita.query.first():
        db.session.merge(Setting(key=FIRST_YEAR_KEY, value=str(first_year())))
        db.session.commit()


def set_first_year(year):
    db.session.merge(Setting(key=FIRST_YEAR_KEY, value=str(int(year))))
    db.session.commit()


def available_years():
    """Auswählbare Kita-Jahre: vom ersten Kita-Jahr der Anwendung bis zum aktuellen Jahr (+ nächstes Jahr)."""
    k = the_kita()
    if not k:
        return []
    cur = period_for(k).year
    oldest = min(first_year(), cur)
    return list(range(cur + 1, max(oldest, cur - 15) - 1, -1))


def active_families():
    return sorted(Family.query.join(Kita).filter(Family.active.is_(True)).all(), key=family_key)


# ---------------------------------------------------------------- Jahresabschluss / Jahre bereinigen

def closing_for(kita_id, year):
    return KitaClosing.query.filter_by(kita_id=kita_id, start_year=year).first()


def pending_closings(ref=None):
    """Abgelaufenes Vorjahr, dessen Jahresabschluss noch aussteht: [(kita, period)] (leer oder ein Eintrag)."""
    ref = ref or date.today()
    k = the_kita()
    if not k:
        return []
    prev = period_for(k, ref, period_for(k, ref).year - 1)
    if prev.year >= first_year() and prev.end <= ref and not closing_for(k.id, prev.year) \
            and db.session.query(Family.id).first():
        return [(k, prev)]
    return []


def closing_preview(kita, year, ref=None):
    """Was ein Jahresabschluss bewirken würde: [(status, bisheriger Übertrag im Folgejahr, manuell?)]."""
    rows = {r.family_id: r for r in FamilyYear.query.join(Family)
            .filter(Family.kita_id == kita.id, FamilyYear.start_year == year + 1)}
    out = []
    for s in compute_statuses(Family.query.filter_by(kita_id=kita.id).all(), ref, year):
        r = rows.get(s.family.id)
        current = float(r.carry_in) if r is not None and r.carry_in is not None else 0.0
        manual = bool(r is not None and r.carry_manual and r.carry_in is not None)
        if s.carry_result or current:
            out.append((s, current, manual))
    return out


def close_year(kita, year, admin_name=None, ref=None):
    """Jahresabschluss: bildet für jede Familie der Kita den Übertrag ins Folgejahr – Mehrstunden, bzw. bei
    einer Grenze für Rückstände (Kita-Einstellung) den Rückstand bis zu dieser Grenze als negativen Übertrag.
    Kann nach Korrekturen erneut ausgeführt werden; manuell eingetragene Überträge bleiben erhalten.
    Rückgabe: (Familien mit Mehrstunden, Summe der Mehrstunden); Rückstände siehe closing_deficits()."""
    ref = ref or date.today()
    if period_for(kita, start_year=year).end > ref:
        raise ValueError("Nur beendete Kita-Jahre können abgeschlossen werden.")
    n, total = 0, 0.0
    for s, _current, manual in closing_preview(kita, year, ref):
        if manual:
            continue
        row = FamilyYear.query.filter_by(family_id=s.family.id, start_year=year + 1).first()
        if s.carry_result:
            row = row or FamilyYear(family_id=s.family.id, start_year=year + 1)
            row.carry_in, row.carry_manual = s.carry_result, False
            db.session.add(row)
            if s.carry_result > 0:
                n += 1
                total += s.carry_result
        elif row is not None:  # Übertrag ist nach Korrektur entfallen
            row.carry_in = None
            if row.archived_done is None:
                db.session.delete(row)
    c = closing_for(kita.id, year) or KitaClosing(kita_id=kita.id, start_year=year)
    c.closed_at, c.closed_by, c.families, c.hours = utcnow(), admin_name, n, round(total, 2)
    db.session.add(c)
    db.session.commit()
    return n, round(total, 2)


def closing_deficits(kita, year):
    """Beim Jahresabschluss übertragene Rückstände ins Folgejahr: (Anzahl Familien, Stunden positiv)."""
    rows = (FamilyYear.query.join(Family).filter(Family.kita_id == kita.id, FamilyYear.start_year == year + 1,
                                                 FamilyYear.carry_manual.is_(False), FamilyYear.carry_in < 0).all())
    return len(rows), round(-sum(float(r.carry_in) for r in rows), 2)


def purge_allowed(kita, year, ref=None):
    """Einzel-Einträge bleiben für das aktuelle und das vorherige Kita-Jahr erhalten; ältere Jahre können
    gelöscht werden, sobald ihr Jahresabschluss durchgeführt wurde. Rückgabe: None oder Grund."""
    ref = ref or date.today()
    if year > period_for(kita, ref).year - 2:
        return "Die Tätigkeiten des aktuellen und des vorherigen Kita-Jahres werden aufbewahrt."
    if not closing_for(kita.id, year):
        return "Bitte zuerst den Jahresabschluss für dieses Kita-Jahr durchführen."
    return None


def purge_year(kita, year, ref=None):
    """Löscht die Einzel-Einträge eines alten, abgeschlossenen Kita-Jahres. Vorher wird die Summe der
    freigegebenen Stunden je Familie (archived_done) gespeichert, damit Stand, Betrag und Überträge des
    Jahres erhalten bleiben. Rückgabe: Anzahl gelöschter Einträge."""
    reason = purge_allowed(kita, year, ref)
    if reason:
        raise ValueError(reason)
    period = period_for(kita, start_year=year)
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
