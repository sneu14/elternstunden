# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Beispieldaten zum Ausprobieren: Familien in Gruppen, Tätigkeiten (auch feste) und Stunden über drei Kita-Jahre.

Enthalten sind Familien in allen Varianten – deutlich im Rückstand bis weit über dem Soll, Ein- und Austritte
im Laufe des Jahres, ein individuelles Kontingent – sowie positive und negative Überträge zwischen den Jahren
(die beiden vergangenen Kita-Jahre sind abgeschlossen, Grenze für Rückstände: 5 h).

Geladen wird nur in eine Datenbank ohne Familien, damit echte Daten nie mit Beispielen vermischt werden.
Die Daten sind bei jedem Laden gleich (fester Zufallswert), die Daten richten sich nach dem heutigen Datum.
"""
import random
from datetime import date, timedelta
from decimal import Decimal

from .calc import add_months, close_year, period_for, set_first_year
from .fixed import month_label
from .models import (FamilyYear, Family, FixedAssignment, FixedBooking, FixedTask, KitaYear, Tag, Task, WorkEntry,
                     db, the_kita, utcnow)

CARRY_LIMIT = 5      # Rückstand, der beim Jahresabschluss höchstens übertragen wird
YEARLY_HOURS = 20

GROUPS = [  # Name, Farbe, Beschreibung
    ("Igel", "#1e88e5", "Kindergartengruppe Igel"),
    ("Bären", "#fb8c00", "Kindergartengruppe Bären"),
    ("Füchse", "#e53935", "Krippengruppe Füchse"),
    ("Gartengruppe", "#43a047", "Eltern, die sich um Garten und Außengelände kümmern"),
    ("Vorstand", "#8e24aa", "Mitglieder des Elternvorstands"),
]

# Name, Gruppen, Anteil am Soll je Kita-Jahr (vorletztes, letztes, aktuelles; None = nicht Mitglied), Extras.
# Vergangene Jahre: Anteil am Jahressoll; aktuelles Jahr: Anteil am Soll bis heute.
FAMILIES = [
    ("Müller", ["Igel"], (1.0, 1.05, 1.0), {"parents": "Anna und Tom Müller", "children": "Lena"}),
    ("Schmidt", ["Igel", "Vorstand"], (1.6, 1.5, 2.5), {"children": "Paul, Mia"}),               # weit über dem Soll
    ("Özdemir", ["Bären"], (0.55, 0.6, 0.0), {"children": "Elif"}),                               # deutlich zurück
    ("Bauer", ["Bären", "Gartengruppe"], (0.9, 0.85, 0.7), {}),                                  # leicht zurück
    ("Weber", ["Füchse"], (1.3, 0.7, 1.2), {"children": "Noah"}),                                 # mal über, mal unter
    ("Hoffmann", ["Füchse"], (0.2, 0.3, 0.3), {"email": None}),                                   # stark zurück
    ("Wagner", ["Igel", "Gartengruppe"], (1.0, 1.25, 4.0), {"children": "Emil, Ida"}),            # Hausmeisterdienst
    ("Becker", ["Bären"], (1.0, 1.0, 1.1), {"hours_override": 10, "note": "Alleinerziehend – halbes Kontingent"}),
    ("Schulz", ["Füchse"], (None, 1.0, 0.8), {"entry": "y1-02-01"}),                               # Eintritt im Februar
    ("Koch", ["Igel"], (None, None, 0.5), {"entry": "y2-10-01"}),                                  # Eintritt im Oktober
    ("Richter", ["Bären"], (0.7, 0.5, None), {"exit": "y1-end", "active": False}),               # ausgeschieden
    ("Klein", ["Füchse"], (1.05, 1.0, 1.4), {"pending": 2}),                                      # offene Einträge
    ("Wolf", ["Gartengruppe"], (0.95, 1.4, 0.0), {}),                                              # lebt vom Übertrag
    ("Neumann", ["Vorstand"], (0.9, 1.0, 1.0), {"manual_carry": 3}),                             # Übertrag aus Papierliste
    ("Zimmermann", [], (0.1, 0.0, 0.0), {"email": None}),                                         # gar nichts geleistet
    ("Krüger", [], (1.2, 1.0, 1.5), {"rejected": 1}),
]

ACTIVITIES = ["Gartenaktion", "Laub rechen", "Kuchen fürs Sommerfest", "Fenster putzen", "Spielzeug reparieren",
              "Ausflug begleiten", "Elternabend vorbereiten", "Sandkasten auffüllen", "Weihnachtsbasar Stand",
              "Wäsche waschen", "Beet umgraben", "Laternenfest aufbauen", "Fahrdienst Ausflug", "Bücherei sortieren",
              "Hecke schneiden", "Flohmarkt Kuchenverkauf", "Malerarbeiten Gruppenraum", "Fahrradcheck"]
PERSONS = [None, None, "Mama", "Papa", "Oma", "Opa"]

FIXED = [  # Titel, Beschreibung, Stunden/Monat, Familie, ab Kita-Jahr (0 = vorletztes)
    ("Hausmeisterdienst", "Kleine Reparaturen, Glühbirnen, Rasenmähen", 1.5, "Wagner", 0),
    ("Wäschedienst", "Handtücher und Lätzchen der Krippe waschen", 1.0, "Becker", 1),
    ("Homepage pflegen", "Termine und Fotos auf der Kita-Homepage aktualisieren", 0.5, "Neumann", 2),
]


class DemoError(RuntimeError):
    pass


def _d(spec, years):
    """'y1-02-01' -> 1.2. im Jahr nach Beginn des Kita-Jahres y1; 'y1-end' -> letzter Tag von Kita-Jahr y1."""
    key, rest = spec.split("-", 1)
    p = years[int(key[1])]
    if rest == "end":
        return p.last_day
    m, d = (int(x) for x in rest.split("-"))
    return date(p.year if m >= p.start.month else p.year + 1, m, d)


def _split(total, rng):
    """Stunden in einzelne Einträge (0,5 bis 4 h, halbe Stunden) aufteilen."""
    left, parts = round(total * 2) / 2, []
    while left > 0:
        h = min(left, rng.choice([1, 1.5, 2, 2, 2.5, 3, 4]))
        parts.append(h)
        left = round(left - h, 2)
    return parts


def load_demo(ref=None):
    """Beispieldaten anlegen. Gibt eine kurze Zusammenfassung zurück."""
    ref = ref or date.today()
    k = the_kita()
    if not k:
        raise DemoError("Es ist keine Kita angelegt – bitte zuerst `flask init-db` ausführen.")
    if Family.query.first():
        raise DemoError("Es sind bereits Familien vorhanden – Beispieldaten werden nur in eine leere Datenbank geladen.")
    rng = random.Random(42)
    k.yearly_hours = YEARLY_HOURS
    k.max_carry_deficit = CARRY_LIMIT
    cur = period_for(k, ref).year
    years = [period_for(k, ref, cur - 2), period_for(k, ref, cur - 1), period_for(k, ref)]
    for p, rate in zip(years, (15, 18, 18)):
        if not KitaYear.query.filter_by(kita_id=k.id, start_year=p.year).first():
            db.session.add(KitaYear(kita_id=k.id, start_year=p.year, hourly_rate=rate))

    tags = {}
    for name, color, desc in GROUPS:
        tags[name] = Tag.query.filter_by(name=name).first() or Tag(name=name, color=color, description=desc)
        db.session.add(tags[name])

    fams, n_entries = {}, 0
    for name, groups, ratios, extra in FAMILIES:
        f = Family(name=name, kita=k, tags=[tags[g] for g in groups],
                   email=extra.get("email", f"familie.{name.lower().replace('ü', 'ue').replace('ö', 'oe')}@example.org"),
                   parents=extra.get("parents"), children=extra.get("children"), note=extra.get("note"),
                   hours_override=extra.get("hours_override"), active=extra.get("active", True),
                   entry_date=_d(extra["entry"], years) if "entry" in extra else None,
                   exit_date=_d(extra["exit"], years) if "exit" in extra else None)
        db.session.add(f)
        fams[name] = f
    db.session.flush()

    # Feste Tätigkeiten: Zuordnung; Buchungen der vergangenen Jahre direkt, das laufende Jahr per book_fixed
    fixed_hours = {}
    for title, desc, hpm, fam, from_year in FIXED:
        t = FixedTask(title=title, description=desc, hours_per_month=hpm, active=True)
        db.session.add(t)
        db.session.flush()
        start = years[from_year].start.replace(day=1)
        db.session.add(FixedAssignment(fixed_task_id=t.id, family_id=fams[fam].id, start_month=start))
        for yi, p in enumerate(years[:2]):
            if yi < from_year:
                continue
            m = start if yi == from_year else p.start.replace(day=1)
            while m < p.end:
                db.session.add(WorkEntry(family_id=fams[fam].id, work_date=max(m, p.start), hours=hpm,
                                         description=f"{title} (feste Tätigkeit, {month_label(m)})",
                                         status=WorkEntry.APPROVED, source="auto", reviewed_by="automatisch",
                                         reviewed_at=utcnow()))
                db.session.add(FixedBooking(fixed_task_id=t.id, family_id=fams[fam].id, month=m, hours=hpm))
                fixed_hours[(fam, yi)] = fixed_hours.get((fam, yi), 0) + hpm
                n_entries += 1
                m = add_months(m, 1)
        # laufendes Jahr: Monate bis heute, wie book_fixed sie am Ende bucht
        m = max(start, years[2].start.replace(day=1))
        while m <= ref.replace(day=1):
            fixed_hours[(fam, 2)] = fixed_hours.get((fam, 2), 0) + hpm
            m = add_months(m, 1)

    # Stunden je Familie und Kita-Jahr
    for name, _groups, ratios, extra in FAMILIES:
        f = fams[name]
        for yi, (p, ratio) in enumerate(zip(years, ratios)):
            if ratio is None:
                continue
            start = max(p.start, f.entry_date or p.start)
            end = min(p.end, (f.exit_date + timedelta(days=1)) if f.exit_date else p.end)
            if yi == 2:
                end = min(end, ref)  # laufendes Jahr: nur bis gestern
            days = (end - start).days
            if days <= 0:
                continue
            per_day = f.yearly_hours / (p.end - p.start).days
            target = per_day * days
            total = max(0.0, target * ratio - fixed_hours.get((name, yi), 0))
            parts = _split(total, rng)
            n_pending = extra.get("pending", 0) if yi == 2 else 0
            for i, h in enumerate(parts):
                d = start + timedelta(days=rng.randrange(days))
                pending = i >= len(parts) - n_pending
                src = "family" if pending or rng.random() < 0.6 else ("import" if yi == 0 and rng.random() < 0.5
                                                                     else "admin")
                db.session.add(WorkEntry(
                    family_id=f.id, work_date=d, hours=Decimal(str(h)), description=rng.choice(ACTIVITIES),
                    person=rng.choice(PERSONS), source=src,
                    status=WorkEntry.PENDING if pending else WorkEntry.APPROVED,
                    reviewed_by=None if pending else "admin", reviewed_at=None if pending else utcnow()))
                n_entries += 1
            for _ in range(extra.get("rejected", 0) if yi == 2 else 0):
                db.session.add(WorkEntry(family_id=f.id, work_date=ref - timedelta(days=3), hours=2,
                                         description="Gartenaktion", source="family", status=WorkEntry.REJECTED,
                                         review_note="Bereits von der Kita eingetragen (doppelt)",
                                         reviewed_by="admin", reviewed_at=utcnow()))
                n_entries += 1
        if extra.get("manual_carry"):
            db.session.add(FamilyYear(family_id=f.id, start_year=years[0].year, carry_in=extra["manual_carry"],
                                      carry_manual=True, note="Übernahme aus der Papierliste"))

    # Tätigkeiten: offen (auch nur für Gruppen), geplant, übernommen und erledigt
    task_specs = [
        ("Laternen basteln für St. Martin", "Material liegt im Bastelraum.", 3, ["Igel"], {}),
        ("Sandkasten auffüllen", "Zwei Kubikmeter Sand werden geliefert – Schaufeln vorhanden.", 2, [], {}),
        ("Fenster putzen Gruppenraum", None, 2, ["Bären"], {}),
        ("Wäsche waschen Krippe", "Eine Woche lang Handtücher mitnehmen und gewaschen zurückbringen.", 1, ["Füchse"], {}),
        ("Beet umgraben und winterfest machen", None, 4, ["Gartengruppe"], {"due": 14}),
        ("Kuchen für den Weihnachtsbasar", None, 1, [], {"visible": 10}),
        ("Spielzeug reparieren", "Kaputte Fahrzeuge aus dem Außengelände.", 2, [], {"booked": "Weber"}),
        ("Adventskranz binden", None, 1.5, ["Vorstand"], {"done": "Neumann"}),
    ]
    for title, desc, hours, groups, opt in task_specs:
        t = Task(title=title, description=desc, kita_id=k.id, estimated_hours=hours, created_by="admin",
                 tags=[tags[g] for g in groups])
        db.session.add(t)
        if "due" in opt:
            t.due_date = ref + timedelta(days=opt["due"])
        if "visible" in opt:
            t.visible_from = ref + timedelta(days=opt["visible"])
        if "booked" in opt:
            t.status, t.family_id, t.booked_at = Task.BOOKED, fams[opt["booked"]].id, utcnow()
        if "done" in opt:
            e = WorkEntry(family_id=fams[opt["done"]].id, work_date=ref - timedelta(days=1), hours=Decimal(str(hours)),
                          description=title, source="family", status=WorkEntry.PENDING)
            db.session.add(e)
            db.session.flush()
            t.status, t.family_id, t.booked_at, t.done_at, t.work_entry = (Task.DONE, e.family_id, utcnow(),
                                                                           utcnow(), e)
            n_entries += 1

    set_first_year(years[0].year)  # alle drei Kita-Jahre anzeigen (committet auch alles bisher Angelegte)
    db.session.commit()

    # vergangene Jahre abschließen: Mehrstunden und Rückstände (bis zur Grenze) werden übertragen
    for p in years[:2]:
        close_year(k, p.year, "Beispieldaten", ref=ref)
    from .fixed import book_fixed
    n_entries += book_fixed(ref)

    carries = FamilyYear.query.filter(FamilyYear.carry_in.isnot(None)).all()
    return {"families": len(fams), "entries": n_entries, "groups": len(tags), "tasks": len(task_specs),
            "fixed": len(FIXED), "years": [p.school_year for p in years],
            "carry_pos": sum(1 for c in carries if c.carry_in > 0),
            "carry_neg": sum(1 for c in carries if c.carry_in < 0)}
