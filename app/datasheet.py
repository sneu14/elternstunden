# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""PDF mit allen zu einer Familie gespeicherten Daten (z.B. für eine Auskunft nach Art. 15 DSGVO)."""
import io
from datetime import datetime

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from .calc import available_years, compute_status, school_year_label
from .models import MailLog, WorkEntry
from .settings import colors
from .utils import now_local, to_local

M = 16 * mm
SOURCES = {"family": "Eltern (App)", "admin": "Verwaltung", "import": "CSV-Import", "auto": "automatisch (feste Tätigkeit)"}


def _h(v):
    if v is None:
        return "–"
    v = round(float(v), 2)
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def _euro(v):
    return f"{float(v or 0):,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def _d(v):
    if v is None:
        return "–"
    return to_local(v).strftime("%d.%m.%Y %H:%M") if isinstance(v, datetime) else v.strftime("%d.%m.%Y")


def _styles():
    col = colors()
    text = HexColor(col["text"])
    return {
        "title": ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=HexColor(col["primary"])),
        "sub": ParagraphStyle("s", fontName="Helvetica", fontSize=9.5, leading=13, textColor=HexColor("#555555")),
        "h2": ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=12, leading=15, textColor=text, spaceBefore=8,
                             spaceAfter=4),
        "p": ParagraphStyle("p", fontName="Helvetica", fontSize=9, leading=12, textColor=text),
        "small": ParagraphStyle("sm", fontName="Helvetica", fontSize=7.5, leading=10, textColor=HexColor("#666666")),
        "cell": ParagraphStyle("c", fontName="Helvetica", fontSize=8, leading=10, textColor=text),
        "cellr": ParagraphStyle("cr", fontName="Helvetica", fontSize=8, leading=10, textColor=text, alignment=TA_RIGHT),
        "th": ParagraphStyle("th", fontName="Helvetica-Bold", fontSize=7.5, leading=9, textColor=HexColor("#555555")),
    }


def _p(txt, style):
    return Paragraph(escape(str(txt if txt not in (None, "") else "–")).replace("\n", "<br/>"), style)


def _table(header, rows, widths, st, num_cols=()):
    data = [[_p(h, st["th"]) for h in header]]
    for r in rows:
        data.append([_p(v, st["cellr"] if i in num_cols else st["cell"]) for i, v in enumerate(r)])
    if not rows:
        data.append([_p("keine Einträge", st["cell"])] + [""] * (len(header) - 1))
    t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    style = [
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, HexColor("#999999")),
        ("LINEBELOW", (0, 1), (-1, -1), 0.3, HexColor("#dddddd")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    if not rows:
        style.append(("SPAN", (0, 1), (-1, 1)))
    t.setStyle(TableStyle(style))
    return t


def _kv(pairs, st, width):
    t = Table([[_p(k, st["th"]), _p(v, st["cell"])] for k, v in pairs], colWidths=[45 * mm, width - 45 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, HexColor("#eeeeee")),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]))
    return t


def build_datasheet(family, admin_name=None):
    st = _styles()
    buf = io.BytesIO()
    created = now_local()
    title = f"Datenauskunft Familie {family.name}"

    def on_page(c, doc):
        c.saveState()
        c.setFont("Helvetica", 7.5)
        c.setFillColor(HexColor("#777777"))
        c.drawString(M, 9 * mm, f"{title} · {family.kita.name} · erstellt am {created.strftime('%d.%m.%Y %H:%M')}")
        c.drawRightString(A4[0] - M, 9 * mm, f"Seite {doc.page}")
        c.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=M, rightMargin=M, topMargin=M, bottomMargin=16 * mm,
                            title=title, author="Elternstunden", subject="Gespeicherte Daten einer Familie")
    width = A4[0] - 2 * M
    f = family
    story = [
        Paragraph(escape(title), st["title"]),
        Paragraph(escape(f"{f.kita.name} · Stand {created.strftime('%d.%m.%Y %H:%M')}"
                         + (f" · erstellt von {admin_name}" if admin_name else "")), st["sub"]),
        Spacer(0, 3 * mm),
        Paragraph("Dieses Dokument enthält alle Daten, die in der Elternstunden-Verwaltung zu dieser Familie gespeichert "
                  "sind. Die Daten werden ausschließlich zur Verwaltung der Elternarbeitsstunden verwendet und nicht an "
                  "Dritte weitergegeben.", st["p"]),
    ]

    # ---- Stammdaten
    story.append(Paragraph("1. Stammdaten", st["h2"]))
    story.append(_kv([
        ("Familienname", f.name),
        ("Eltern", f.parents),
        ("Kind(er)", f.children),
        ("E-Mail-Adresse(n)", ", ".join(f.email_list) or None),
        ("Kita", f.kita.name),
        ("Gruppen", ", ".join(t.name for t in f.tags) or None),
        ("Eintritt", _d(f.entry_date) if f.entry_date else None),
        ("Austritt", _d(f.exit_date) if f.exit_date else None),
        ("Stundenkontingent", f"{_h(f.yearly_hours)} h pro Kita-Jahr "
                              + ("(individuell festgelegt)" if f.hours_override is not None else "(Standard der Kita)")),
        ("Status", "aktiv" if f.active else "inaktiv"),
        ("Interne Notiz", f.note),
    ], st, width))

    # ---- Zugang & Einstellungen
    story.append(Paragraph("2. Zugang und Einstellungen", st["h2"]))
    story.append(_kv([
        ("Persönlicher Zugangscode", f"vorhanden, erstellt am {_d(f.token_created_at)} – aus Sicherheitsgründen hier "
                                     "nicht abgedruckt"),
        ("Monatliche Status-Mail", "ja" if f.send_mail else "nein"),
    ], st, width))

    # ---- Jahreswerte
    years = sorted(set(available_years(f.kita_id)) | {r.start_year for r in f.years})
    notes = {r.start_year: r for r in f.years}
    rows = []
    for y in years:
        s = compute_status(f, start_year=y)
        if not (s.member_days or s.done or s.pending or s.carry_in):
            continue
        extra = []
        r = notes.get(y)
        if s.carry_in:
            extra.append(s.carry_label)
        if r is not None and r.note:
            extra.append(r.note)
        if s.archived:
            extra.append(f"{_h(s.archived)} h ohne Einzel-Einträge (bereinigt)")
        rows.append([school_year_label(y), _h(s.yearly_target), _h(s.target_to_date), _h(s.done), _h(s.carry_in),
                     _h(s.diff), _h(s.carry_out), _euro(s.amount_to_date) if s.rate else "–", "; ".join(extra) or ""])
    story.append(Paragraph("3. Stand je Kita-Jahr", st["h2"]))
    story.append(_table(["Kita-Jahr", "Jahres-\nsoll", "Soll bis heute", "geleistet", "Übertrag rein", "Differenz",
                         "Übertrag raus", "Betrag", "Hinweis"], rows,
                        [17 * mm, 14 * mm, 15 * mm, 15 * mm, 15 * mm, 15 * mm, 15 * mm, 18 * mm, width - 124 * mm],
                        st, num_cols=(1, 2, 3, 4, 5, 6, 7)))
    story.append(Paragraph("Stunden in Stunden (h). Betrag = fehlende Stunden gegenüber dem Soll × Betrag pro fehlender "
                           "Stunde des Kita-Jahres.", st["small"]))

    # ---- Einträge
    entries = WorkEntry.query.filter_by(family_id=f.id).order_by(WorkEntry.work_date, WorkEntry.id).all()
    rows = []
    for e in entries:
        review = ""
        if e.reviewed_at:
            review = f"{_d(e.reviewed_at)}" + (f", {e.reviewed_by}" if e.reviewed_by else "")
        if e.review_note:
            review += f" – {e.review_note}"
        rows.append([_d(e.work_date), _h(e.hours), e.description + (f" ({e.person})" if e.person else ""),
                     e.status_label, SOURCES.get(e.source, e.source), _d(e.created_at), review])
    story.append(Paragraph(f"4. Stundeneinträge ({len(entries)})", st["h2"]))
    story.append(_table(["Datum", "Std.", "Tätigkeit (Person)", "Status", "erfasst durch", "erfasst am", "geprüft"],
                        rows, [18 * mm, 11 * mm, width - 131 * mm, 20 * mm, 22 * mm, 25 * mm, 35 * mm], st,
                        num_cols=(1,)))

    # ---- Tätigkeiten
    from .models import Task
    tasks = Task.query.filter_by(family_id=f.id).order_by(Task.booked_at).all()
    rows = [[t.title, t.status_label, _d(t.booked_at), _d(t.done_at) if t.done_at else "–",
             f"{_h(t.work_entry.hours)} h" if t.work_entry else "–"] for t in tasks]
    story.append(Paragraph(f"5. Übernommene Tätigkeiten ({len(tasks)})", st["h2"]))
    story.append(_table(["Tätigkeit", "Status", "übernommen am", "erledigt am", "Stunden"], rows,
                        [width - 100 * mm, 22 * mm, 28 * mm, 28 * mm, 22 * mm], st))

    # ---- Feste Tätigkeiten
    from .fixed import month_label
    from .models import FixedBooking
    rows = [[a.fixed_task.title, f"{_h(a.fixed_task.hours_per_month)} h", month_label(a.start_month),
             "aktiv" if a.fixed_task.active else "pausiert"]
            for a in sorted(f.fixed_assignments, key=lambda a: a.fixed_task.title.lower())]
    n_book = FixedBooking.query.filter_by(family_id=f.id).count()
    story.append(Paragraph(f"6. Feste Tätigkeiten ({len(rows)})", st["h2"]))
    story.append(_table(["Tätigkeit", "pro Monat", "ab", "Status"], rows,
                        [width - 80 * mm, 22 * mm, 36 * mm, 22 * mm], st))
    if n_book:
        story.append(Paragraph(f"Automatisch gebuchte Monate: {n_book} (als Einträge in Abschnitt 4 enthalten, "
                               "Herkunft „automatisch“).", st["p"]))

    # ---- Mail-Protokoll
    logs = MailLog.query.filter_by(family_id=f.id).order_by(MailLog.sent_at).all()
    rows = [[_d(l.sent_at), l.recipients, l.period_key or ("manuell" if l.manual else ""),
             "gesendet" if l.success else f"Fehler: {l.error or ''}"] for l in logs]
    story.append(Paragraph(f"7. Versandprotokoll der Status-Mails ({len(logs)})", st["h2"]))
    story.append(_table(["Zeitpunkt", "Empfänger", "Monat", "Ergebnis"], rows,
                        [30 * mm, width - 95 * mm, 20 * mm, 45 * mm], st))

    story.append(KeepTogether([
        Paragraph("8. Weitere Hinweise", st["h2"]),
        Paragraph("Kurzzeitig (höchstens 24 Stunden) werden zum Schutz vor Missbrauch außerdem Zeitpunkte von "
                  "Einreichungen und fehlgeschlagenen Anmeldeversuchen gespeichert. Server-Protokolle werden fortlaufend "
                  "überschrieben. Weitere Informationen enthalten die Datenschutzhinweise der Anwendung.", st["p"]),
    ]))
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()
