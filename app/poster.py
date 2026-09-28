# SPDX-License-Identifier: GPL-2.0-only
# Copyright (C) 2026 Sebastian Neu
"""PDF-Aushang: aktueller Stand der Elternstunden einer Kita – ohne Angaben zu einzelnen Familien."""
import io
from datetime import date

from reportlab.graphics import renderPDF
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.widgets.markers import makeMarker
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

from .calc import STATUS, families_for_year, monthly_series, status_for
from .settings import colors, get_logo
from .tasks import free_summary, open_tasks_for_poster

W, H = A4
M = 18 * mm  # Seitenrand
RASTER = {"image/png", "image/jpeg", "image/gif"}


def fmt_h(v):
    v = round(float(v or 0), 1)
    s = f"{v:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s[:-2] if s.endswith(",0") else s


def kita_summary(kita, year=None):
    statuses = families_for_year(kita.id, year)
    total = sum(s.total for s in statuses)
    soll_bisher = sum(s.target_to_date for s in statuses)
    soll = sum(s.yearly_target for s in statuses)
    n = len(statuses)
    diff = round(total - soll_bisher, 2)
    counts = {k: 0 for k in STATUS}
    for s in statuses:
        counts[s.status] += 1
    return {
        "statuses": statuses, "n": n, "total": total, "soll_bisher": soll_bisher, "soll": soll, "diff": diff,
        "carry": sum(s.carry_in for s in statuses), "done": sum(s.done for s in statuses),
        "remaining": max(0.0, soll - total), "counts": counts,
        # Ampel der ganzen Kita: durchschnittlicher Rückstand pro Familie
        "status": status_for(-diff / n) if n else "green",
        "period": statuses[0].period if statuses else None,
        "series": monthly_series(statuses),
        "free": free_summary(kita.id),
    }


def _headline(d):
    if not d["soll_bisher"]:
        return f"Toller Start: schon {fmt_h(d['total'])} Stunden!" if d["total"] else "Das Kita-Jahr hat begonnen!"
    if d["diff"] >= 0.05:
        return f"Wir liegen {fmt_h(d['diff'])} Stunden vor dem Plan!"
    if d["diff"] > -0.05:
        return "Wir liegen genau im Plan!"
    return f"Uns fehlen noch {fmt_h(-d['diff'])} Stunden zum Plan."


def summary_subline(d):
    if d["soll_bisher"]:
        pct = round(100 * d["total"] / d["soll_bisher"])
        return f"{fmt_h(d['total'])} von {fmt_h(d['soll_bisher'])} geplanten Stunden bis heute geleistet ({pct} %)"
    return "Der Plan zählt ab dem ersten abgeschlossenen Monat – jede Stunde bringt Vorsprung."


def _text(c, x, y, txt, size=10, font="Helvetica", color=None, align="left"):
    c.setFont(font, size)
    c.setFillColor(color or HexColor(colors()["text"]))
    {"left": c.drawString, "center": c.drawCentredString, "right": c.drawRightString}[align](x, y, txt)


def _fit(c, txt, font, size, width, min_size=8):
    """Schriftgröße so weit verkleinern, dass der Text in die Breite passt."""
    while size > min_size and c.stringWidth(txt, font, size) > width:
        size -= 0.5
    return size


def _wrap(c, x, y, txt, width, size=10, leading=None, font="Helvetica", color=None):
    leading = leading or size * 1.35
    for line in simpleSplit(txt, font, size, width):
        _text(c, x, y, line, size, font, color)
        y -= leading
    return y


def _chart(d, width, height):
    col = colors()
    s = d["series"]
    dr = Drawing(width, height)
    lp = LinePlot()
    lp.x, lp.y, lp.width, lp.height = 34, 34, width - 44, height - 60
    soll = [(i, v) for i, v in enumerate(s["soll_cum"])]
    ist = [(i, v) for i, v in enumerate(s["ist_cum"]) if v is not None]
    lp.data = [soll, ist or [(0, 0)]]
    lp.lines[0].strokeColor = HexColor("#8a96a3")
    lp.lines[0].strokeDashArray = [4, 3]
    lp.lines[0].strokeWidth = 1.5
    lp.lines[1].strokeColor = HexColor(col["primary"])
    lp.lines[1].strokeWidth = 3
    lp.lines[1].symbol = makeMarker("FilledCircle", size=4, fillColor=HexColor(col["primary"]),
                                    strokeColor=HexColor(col["primary"]))  # sichtbar auch bei nur einem Monat
    lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = 0, max(len(s["labels"]) - 1, 1)
    lp.xValueAxis.valueSteps = list(range(len(s["labels"])))
    lp.xValueAxis.labelTextFormat = lambda v: s["labels"][int(v)] if 0 <= int(v) < len(s["labels"]) else ""
    lp.xValueAxis.labels.fontSize = 7
    lp.xValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.valueMin = 0
    lp.yValueAxis.labels.fontSize = 7
    lp.yValueAxis.labelTextFormat = lambda v: fmt_h(v)
    dr.add(lp)
    leg = Legend()
    leg.x, leg.y = 40, height - 10
    leg.alignment = "right"
    leg.columnMaximum = 1
    leg.fontSize = 8
    leg.fontName = "Helvetica"
    leg.dx, leg.dy = 14, 3
    leg.deltax = 150
    leg.colorNamePairs = [(lp.lines[1].strokeColor, "geleistet (kumuliert)"), (lp.lines[0].strokeColor, "Plan (kumuliert)")]
    dr.add(leg)
    dr.add(String(4, height - 34, "Std.", fontSize=7, fontName="Helvetica", fillColor=HexColor("#666666")))
    return dr


def _page(c, kita, d, note, contact):
    col = colors()
    primary, text = HexColor(col["primary"]), HexColor(col["text"])
    st_color = HexColor(col[d["status"]])
    y = H - M

    # ---- Kopf
    logo = get_logo()
    x_title = M
    if logo and logo.mimetype in RASTER:
        try:
            img = ImageReader(io.BytesIO(logo.data))
            iw, ih = img.getSize()
            scale = min(45 * mm / iw, 22 * mm / ih)
            dw, dh = iw * scale, ih * scale
            c.drawImage(img, M, y - 22 * mm + (22 * mm - dh) / 2, dw, dh, mask="auto")
            x_title = M + dw + 6 * mm
        except Exception:  # noqa: BLE001 – defektes Logo verhindert den Aushang nicht
            pass
    _text(c, x_title, y - 8 * mm, "Elternstunden", 26, "Helvetica-Bold", primary)
    _text(c, x_title, y - 15 * mm, kita.name, _fit(c, kita.name, "Helvetica-Bold", 15, W - M - x_title), "Helvetica-Bold", text)
    per = d["period"]
    sub = f"Kita-Jahr {per.school_year} ({per.label})  ·  Stand {date.today().strftime('%d.%m.%Y')}" if per else ""
    _text(c, x_title, y - 21 * mm, sub, 10, color=HexColor("#555555"))
    y -= 30 * mm

    # ---- großer Statuskasten
    box_h = 34 * mm
    c.setFillColor(st_color)
    c.roundRect(M, y - box_h, W - 2 * M, box_h, 5 * mm, fill=1, stroke=0)
    inner = W - 2 * M - 10 * mm
    head = _headline(d)
    _text(c, W / 2, y - 14 * mm, head, _fit(c, head, "Helvetica-Bold", 22, inner), "Helvetica-Bold", white, "center")
    sub = summary_subline(d)
    _text(c, W / 2, y - 23 * mm, sub, _fit(c, sub, "Helvetica", 12, inner), "Helvetica", white, "center")
    _text(c, W / 2, y - 29.5 * mm, STATUS[d["status"]][0], 10, "Helvetica-Bold", white, "center")
    y -= box_h + 8 * mm

    # ---- Kennzahlen
    kpis = [(fmt_h(d["total"]), "Stunden geleistet" + (" (inkl. Übertrag)" if d["carry"] else "")),
            (fmt_h(d["soll_bisher"]), "Plan bis heute"),
            (fmt_h(d["soll"]), "Jahresziel"),
            (fmt_h(d["remaining"]), "noch bis zum Jahresziel")]
    kw = (W - 2 * M - 3 * 4 * mm) / 4
    for i, (v, l) in enumerate(kpis):
        x = M + i * (kw + 4 * mm)
        c.setFillColor(HexColor("#f3f5f8"))
        c.roundRect(x, y - 20 * mm, kw, 20 * mm, 3 * mm, fill=1, stroke=0)
        _text(c, x + kw / 2, y - 10 * mm, v, 18, "Helvetica-Bold", text, "center")
        _wrap(c, x + 3 * mm, y - 15.5 * mm, l, kw - 6 * mm, 8, color=HexColor("#555555"))
    y -= 28 * mm

    # ---- Fortschritt zum Jahresziel
    _text(c, M, y, "Fortschritt zum Jahresziel", 11, "Helvetica-Bold")
    frac = min(1.0, d["total"] / d["soll"]) if d["soll"] else 1.0
    _text(c, W - M, y, f"{round(frac * 100)} % des Jahresziels erreicht", 9, "Helvetica-Bold", primary, "right")
    y -= 6 * mm
    bw, bh = W - 2 * M, 7 * mm
    c.setFillColor(HexColor("#e3e7ec"))
    c.roundRect(M, y - bh, bw, bh, bh / 2, fill=1, stroke=0)
    if frac > 0:
        c.setFillColor(primary)
        c.roundRect(M, y - bh, max(bh, bw * frac), bh, bh / 2, fill=1, stroke=0)
    if d["soll"]:
        mx = M + bw * min(1.0, d["soll_bisher"] / d["soll"])
        c.setStrokeColor(text)
        c.setLineWidth(2)
        c.line(mx, y + 1.5 * mm, mx, y - bh - 1.5 * mm)
        # Beschriftung am Rand nicht über die Seite hinausragen lassen
        align = "right" if mx > M + bw - 12 * mm else ("left" if mx < M + 12 * mm else "center")
        _text(c, mx, y - bh - 5 * mm, "Plan heute", 7,
              color=HexColor("#555555"), align=align)
    y -= bh + 12 * mm

    # ---- Verlauf
    _text(c, M, y, "Verlauf im Kita-Jahr", 11, "Helvetica-Bold")
    # Diagramm verkleinern, wenn unten "Noch frei" und ein Hinweistext Platz brauchen
    extra = (8 * mm if d["free"]["count"] else 0)
    if note:
        extra += len(simpleSplit(note, "Helvetica-Bold", 11, bw - 10 * mm)[:5]) * 5.2 * mm + 9 * mm
    ch = max(38 * mm, 62 * mm - max(0, extra - 26 * mm))
    renderPDF.draw(_chart(d, W - 2 * M, ch), c, M, y - ch - 2 * mm)
    y -= ch + 10 * mm

    # ---- Familien nach Ampel (anonym)
    _text(c, M, y, "So stehen die Familien (ohne Namen)", 11, "Helvetica-Bold")
    y -= 6 * mm
    n = d["n"] or 1
    x = M
    for key in ("green", "neutral", "yellow", "red"):
        cnt = d["counts"][key]
        if not cnt:
            continue
        w = bw * cnt / n
        c.setFillColor(HexColor(col[key]))
        c.rect(x, y - 7 * mm, w, 7 * mm, fill=1, stroke=0)
        if w > 10 * mm:
            _text(c, x + w / 2, y - 4.8 * mm, str(cnt), 9, "Helvetica-Bold", white, "center")
        x += w
    y -= 12 * mm
    lx = M
    for key in ("green", "neutral", "yellow", "red"):
        c.setFillColor(HexColor(col[key]))
        c.rect(lx, y - 1 * mm, 3.5 * mm, 3.5 * mm, fill=1, stroke=0)
        label = f"{STATUS[key][0]}: {d['counts'][key]}"
        _text(c, lx + 5 * mm, y - 0.2 * mm, label, 8.5)
        lx += c.stringWidth(label, "Helvetica", 8.5) + 12 * mm
    y -= 9 * mm
    fr = d["free"]
    if fr["count"] and d.get("with_tasks", True):
        txt = (f"Noch frei: {fr['count']} Tätigkeit{'en' if fr['count'] != 1 else ''}"
               + (f" mit ca. {fmt_h(fr['hours'])} Stunden" if fr["hours"] else "") + " – Übersicht auf der nächsten Seite.")
        _text(c, M, y, txt, 10.5, "Helvetica-Bold", primary)
        y -= 8 * mm
    elif d.get("with_tasks", True):
        _text(c, M, y, "Derzeit sind keine offenen Tätigkeiten ausgeschrieben.", 10.5, "Helvetica-Bold", HexColor("#555555"))
        y -= 8 * mm

    # ---- Hinweis der Kita
    if note:
        lines = simpleSplit(note, "Helvetica-Bold", 11, bw - 10 * mm)[:5]
        nh = len(lines) * 5.2 * mm + 5 * mm
        c.setFillColor(HexColor("#f3f5f8"))
        c.roundRect(M, y - nh, bw, nh, 3 * mm, fill=1, stroke=0)
        c.setFillColor(primary)
        c.rect(M, y - nh, 1.8 * mm, nh, fill=1, stroke=0)
        ty = y - 6 * mm
        for line in lines:
            _text(c, M + 6 * mm, ty, line, 11, "Helvetica-Bold")
            ty -= 5.2 * mm
        y -= nh + 4 * mm

    # ---- Fuß
    c.setStrokeColor(HexColor("#dddddd"))
    c.setLineWidth(0.5)
    c.line(M, M + 14 * mm, W - M, M + 14 * mm)
    foot = ("Jede Stunde zählt – vielen Dank für Ihre Unterstützung! Stunden tragen Sie mit Ihrem persönlichen "
            "QR-Code in der Elternstunden-App ein.")
    if contact:
        foot += f" Fragen: {contact}"
    _wrap(c, M, M + 9 * mm, foot, bw, 8.5, color=HexColor("#444444"))
    _text(c, M, M, "Dieser Aushang enthält keine Angaben zu einzelnen Familien.", 7, color=HexColor("#888888"))


def _qr(url, size):
    w = QrCodeWidget(url, barLevel="M")
    x1, y1, x2, y2 = w.getBounds()
    dr = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    dr.add(w)
    return dr


def _scissors(c, x, y, size):
    """Schere als Vektorgrafik (Klingen zeigen nach links) – unabhängig von Schriftarten im PDF-Betrachter."""
    c.saveState()
    c.setDash()
    c.setStrokeColor(HexColor("#333333"))
    c.setLineWidth(0.9)
    r = size * 0.16
    hx = x + size - r                       # Griffe rechts
    up, lo = (hx, y + size * 0.26), (hx, y - size * 0.26)
    c.circle(*up, r, stroke=1, fill=0)
    c.circle(*lo, r, stroke=1, fill=0)
    # Klingen: vom Griff über den Drehpunkt hinaus nach links, gekreuzt
    c.line(up[0] - r * 0.9, up[1] - r * 0.4, x, y - size * 0.10)
    c.line(lo[0] - r * 0.9, lo[1] + r * 0.4, x, y + size * 0.10)
    c.restoreState()


def _task_pages(c, kita, tasks, base_url):
    """Offene Tätigkeiten mit QR-Code zum direkten Aufruf in der Eltern-App (so viele Seiten wie nötig)."""
    col = colors()
    primary, text, grey = HexColor(col["primary"]), HexColor(col["text"]), HexColor("#555555")
    qr, row_h, bw = 24 * mm, 30 * mm, W - 2 * M
    fr = free_summary(kita.id)

    def header(first):
        y = H - M
        _text(c, M, y - 7 * mm, "Offene Tätigkeiten" + ("" if first else " (Fortsetzung)"), 20, "Helvetica-Bold", primary)
        _text(c, M, y - 13.5 * mm, f"{kita.name} · Stand {date.today().strftime('%d.%m.%Y')} · {fr['count']} frei"
              + (f", zusammen ca. {fmt_h(fr['hours'])} Stunden" if fr["hours"] else ""), 10, color=grey)
        if first:
            _wrap(c, M, y - 20 * mm, "QR-Code mit dem Handy scannen, Tätigkeit in der Elternstunden-App übernehmen und "
                  "nach Erledigung dort die Stunden eintragen. Wer zuerst übernimmt, bekommt die Aufgabe.", bw, 9.5, color=text)
            hint = ("Wichtig: Die QR-Codes funktionieren nur, wenn Sie auf Ihrem Handy vorher einmal Ihren persönlichen "
                    "QR-Code gescannt haben. Alle offenen Tätigkeiten finden Sie auch direkt in der App unter „Tätigkeiten“.")
            lines = simpleSplit(hint, "Helvetica-Bold", 9, bw - 8 * mm)
            hh = len(lines) * 4.2 * mm + 4 * mm
            c.setFillColor(HexColor(colors()["yellow"]))
            c.rect(M, y - 29 * mm - hh, 1.6 * mm, hh, fill=1, stroke=0)
            ty = y - 29 * mm - 4.5 * mm
            for line in lines:
                _text(c, M + 4.5 * mm, ty, line, 9, "Helvetica-Bold", text)
                ty -= 4.2 * mm
            return y - 33 * mm - hh
        return y - 20 * mm

    # ---- Abreißzettel: jede Tätigkeit ist ein Streifen. Die gestrichelten Schnittlinien laufen vom rechten
    # Seitenrand bis zur senkrechten Abreißlinie; die Leiste links bleibt am Aushang hängen.
    row_h = 32 * mm
    spine_w = 15 * mm
    xs = M + spine_w                       # senkrechte Abreißlinie
    bottom_limit = M + 9 * mm

    def draw_cut_lines(bounds):
        if len(bounds) < 2:
            return
        top, bottom = bounds[0], bounds[-1]
        c.saveState()
        # senkrechte Abreißlinie (gepunktet)
        c.setStrokeColor(HexColor("#666666"))
        c.setLineWidth(0.8)
        c.setDash(1, 2.5)
        c.line(xs, top, xs, bottom)
        # waagerechte Schnittlinien (gestrichelt) bis zum Seitenrand, mit Schere
        c.setDash(4, 3)
        for yb in bounds:
            c.line(xs, yb, W, yb)
            c.setFillColor(white)
            c.rect(W - M + 0.5 * mm, yb - 2.6 * mm, 6.5 * mm, 5.2 * mm, fill=1, stroke=0)
            _scissors(c, W - M + 1 * mm, yb, 5.5 * mm)
        c.setDash()
        # Beschriftung der Leiste (senkrecht)
        c.translate(M + spine_w / 2 + 1.2 * mm, (top + bottom) / 2)
        c.rotate(90)
        _text(c, 0, 0, "Elternstunden · Tätigkeit abreißen und QR-Code scannen", 8.5, "Helvetica-Bold", primary, "center")
        c.restoreState()
        _text(c, xs + 1.5 * mm, bottom - 4 * mm, "Streifen an den gestrichelten Linien bis zur gepunkteten Linie einschneiden – "
              "dann kann man die Tätigkeit abreißen.", 7, color=HexColor("#777777"))

    y = header(True) - 2 * mm
    bounds = [y]
    for t in tasks:
        if y - row_h < bottom_limit:
            draw_cut_lines(bounds)
            _text(c, M, M, "Dieser Aushang enthält keine Angaben zu einzelnen Familien.", 7, color=HexColor("#888888"))
            c.showPage()
            y = header(False) - 2 * mm
            bounds = [y]
        top, bot = y - 1.5 * mm, y - row_h + 1.5 * mm
        c.setFillColor(HexColor("#f3f5f8"))
        c.roundRect(xs + 2 * mm, bot, W - M - xs - 2 * mm, top - bot, 2.5 * mm, fill=1, stroke=0)
        if t.tags:  # Farbstreifen in den Farben der Gruppen, untereinander aufgeteilt
            sh = (top - bot - 3 * mm) / len(t.tags)
            for i, tg in enumerate(t.tags):
                c.setFillColor(HexColor(tg.color))
                c.roundRect(xs + 3.2 * mm, top - 1.5 * mm - (i + 1) * sh, 2 * mm,
                            sh - (0.6 * mm if i < len(t.tags) - 1 else 0), 1 * mm, fill=1, stroke=0)
        renderPDF.draw(_qr(f"{base_url}/app/taetigkeiten/{t.id}", qr), c, W - M - qr - 3 * mm, bot + (top - bot - qr) / 2)
        tx = xs + 7.5 * mm
        tw = W - M - qr - 8 * mm - tx
        _text(c, tx, y - 7.5 * mm, t.title, _fit(c, t.title, "Helvetica-Bold", 12.5, tw), "Helvetica-Bold", text)
        meta = []
        if t.estimated_hours:
            meta.append(f"ca. {fmt_h(t.estimated_hours)} h")
        if t.due_date:
            meta.append(f"bis {t.due_date.strftime('%d.%m.%Y')}")
        mx = tx
        if meta:
            line = "  ·  ".join(meta)
            _text(c, tx, y - 12.5 * mm, line, 9, "Helvetica-Bold", primary)
            mx += c.stringWidth(line, "Helvetica-Bold", 9) + 4 * mm
        if t.tags:  # Gruppen als farbige Chips wie in der App
            _text(c, mx, y - 12.5 * mm, "nur für:", 8.5, "Helvetica", grey)
            mx += c.stringWidth("nur für:", "Helvetica", 8.5) + 2 * mm
            for tg in t.tags:
                cw = c.stringWidth(tg.name, "Helvetica-Bold", 8) + 5 * mm
                if mx + cw > tx + tw:  # kein Platz mehr: Rest zusammenfassen
                    _text(c, mx, y - 12.5 * mm, f"+{len(t.tags) - t.tags.index(tg)}", 8.5, "Helvetica-Bold", grey)
                    break
                c.setFillColor(HexColor(tg.color))
                c.roundRect(mx, y - 14 * mm, cw, 4.6 * mm, 2.3 * mm, fill=1, stroke=0)
                _text(c, mx + cw / 2, y - 12.6 * mm, tg.name, 8, "Helvetica-Bold", HexColor(tg.text_color), "center")
                mx += cw + 1.5 * mm
        if t.description:
            all_lines = simpleSplit(t.description.replace("\n", " "), "Helvetica", 8.5, tw)
            ly = y - 17.5 * mm
            for i, line in enumerate(all_lines[:3]):
                if i == 2 and len(all_lines) > 3:
                    line = line.rstrip()[:-1] + "…"
                _text(c, tx, ly, line, 8.5, color=grey)
                ly -= 3.8 * mm
        y -= row_h
        bounds.append(y)
    draw_cut_lines(bounds)
    _text(c, M, M, "Dieser Aushang enthält keine Angaben zu einzelnen Familien.", 7, color=HexColor("#888888"))


def build_poster(kitas, year=None, note=None, with_tasks=True, base_url="", info=None):
    """Erzeugt das PDF (eine A4-Seite pro Kita) und gibt die Bytes zurück.
    info (optional, dict) wird mit Angaben für das Protokoll gefüllt."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, pageCompression=1)
    c.setTitle("Elternstunden – Aushang")
    c.setAuthor("Elternstunden")
    c.setSubject("Stand der Elternarbeitsstunden")
    pages, task_pages, n_tasks = 0, 0, 0
    for k in kitas:
        d = kita_summary(k, year)
        d["with_tasks"] = with_tasks
        if d["n"]:
            _page(c, k, d, (note or "").strip(), k.contact_email)
            c.showPage()
            pages += 1
        # offene Tätigkeiten hängen nicht davon ab, ob im gewählten Kita-Jahr Familien vorhanden sind
        tasks = open_tasks_for_poster(k.id) if with_tasks else []
        n_tasks += len(tasks)
        if tasks:
            before = c.getPageNumber()
            _task_pages(c, k, tasks, base_url)
            c.showPage()
            task_pages += c.getPageNumber() - before
            pages += 1
    if not pages:
        _text(c, W / 2, H / 2, "Für die Auswahl liegen keine Familien vor.", 14, align="center")
        c.showPage()
    c.save()
    if info is not None:
        info.update(task_pages=task_pages, open_tasks=n_tasks, with_tasks=with_tasks)
    return buf.getvalue()
