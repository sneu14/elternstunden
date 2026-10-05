# SPDX-License-Identifier: GPL-2.0-or-later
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
from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

from .calc import STATUS, ahead_summary, ceil_hours, families_for_year, monthly_series, status_for
from .settings import colors, get_logo
from .tasks import free_summary, open_tasks_for_poster

W, H = A4
M = 18 * mm  # Seitenrand
RASTER = {"image/png", "image/jpeg", "image/gif"}


def fmt_h(v):
    v = round(float(v or 0), 1)
    s = f"{v:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s[:-2] if s.endswith(",0") else s


def fmt_whole(v):
    """Ganze Stunden, kaufmännisch gerundet (Info-Dashboard: Kennzahlen ohne Nachkommastellen)."""
    from decimal import ROUND_HALF_UP, Decimal
    n = int(Decimal(str(float(v or 0))).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return f"{n:,}".replace(",", ".")


SCAN_TODAY = ("Bitte den QR-Code auf dem Streifen noch am selben Tag scannen – nicht übernommene Aufgaben "
              "werden am nächsten Tag wieder ausgehängt.")


def kita_summary(kita, year=None):
    """Stand der Kita für Aushang und Info-Dashboard: nur in diesem Kita-Jahr geleistete Stunden;
    Plan und Jahresziel sind je Familie um den Übertrag aus dem Vorjahr gekürzt."""
    statuses = families_for_year(kita.id, year)
    total = round(sum(s.done for s in statuses), 2)
    # für Eltern: bisheriges Soll auf volle Stunden aufgerundet (Aushang, Info-Dashboard)
    soll_bisher = ceil_hours(sum(s.net_target_to_date for s in statuses))
    soll = round(sum(s.net_yearly_target for s in statuses), 2)
    n = len(statuses)
    diff = round(total - soll_bisher, 2)
    exact_diff = round(total - sum(s.net_target_to_date for s in statuses), 2)
    counts = {k: 0 for k in STATUS}
    for s in statuses:
        counts[s.status] += 1
    return {
        "statuses": statuses, "n": n, "total": total, "soll_bisher": soll_bisher, "soll": soll, "diff": diff,
        "carry": sum(s.carry_in for s in statuses), "done": sum(s.done for s in statuses),
        "remaining": max(0.0, soll - total), "counts": counts,
        # Ampel der ganzen Kita: durchschnittlicher Rückstand pro Familie – genau gerechnet wie die Familien-Ampel
        "status": status_for(-exact_diff / n) if n else "green",
        "period": statuses[0].period if statuses else None,
        "series": monthly_series(statuses, net=True),
        "free": free_summary(kita.id, published_only=True),
        "ahead": ahead_summary(statuses),
    }


def free_text(count):
    """Satz für Eltern (Aushang, Info-Dashboard): wie viele Tätigkeiten noch frei sind."""
    return "Es ist noch 1 Tätigkeit frei" if count == 1 else f"Es sind noch {count} Tätigkeiten frei"


def ahead_text(a, fmt=fmt_h):
    """Satz für Eltern (Aushang, Info-Dashboard); leer, solange noch keine Familie über dem Soll liegt."""
    if not a["count"]:
        return ""
    fam = "1 Familie hat" if a["count"] == 1 else f"{a['count']} Familien haben"
    h = fmt(a["hours"])
    return f"{fam} schon zusammen {h} {'Stunde' if h == '1' else 'Stunden'} mehr geleistet als geplant – vielen Dank!"


def _headline(d, fmt=fmt_h):
    if not d["soll_bisher"]:
        if not d["total"]:
            return "Das Kita-Jahr hat begonnen!"
        t = fmt(d["total"])
        return f"Toller Start: schon {t} {'Stunde' if t == '1' else 'Stunden'}!"
    h = fmt(abs(d["diff"]))
    std = "Stunde" if h == "1" else "Stunden"
    if h == "0":  # nach der Rundung kein Unterschied
        return "Wir sind genau im Soll!"
    if d["diff"] > 0:
        return f"Wir sind {h} {std} vor unserem Soll!"
    return f"Wir sind {h} {std} hinter unserem Soll."


def headline_parts(text):
    """Überschrift in (davor, Zahl, danach) zerlegen – nur die Zahl wird fett gesetzt."""
    import re
    m = re.search(r"\d[\d.,]*\d|\d", text)
    return (text[:m.start()], m.group(0), text[m.end():]) if m else (text, "", "")


def _draw_headline(c, x_center, y, text, size, color):
    """Zentrierte Überschrift, nur die Zahl fett."""
    parts = headline_parts(text)
    fonts = ("Helvetica", "Helvetica-Bold", "Helvetica")
    widths = [c.stringWidth(p, f, size) for p, f in zip(parts, fonts)]
    # ein Textobjekt mit Schriftwechsel – so bleibt die Zeile beim Kopieren/Durchsuchen zusammenhängend
    t = c.beginText(x_center - sum(widths) / 2, y)
    t.setFillColor(color)
    for p, f in zip(parts, fonts):
        if p:
            t.setFont(f, size)
            t.textOut(p)
    c.drawText(t)


def summary_subline(d, fmt=fmt_h):
    if d["soll_bisher"]:
        pct = round(100 * d["total"] / d["soll_bisher"])
        return f"{fmt(d['total'])} von {fmt(d['soll_bisher'])} geplanten Stunden bis heute geleistet ({pct} %)"
    return "Der Plan wächst ab morgen jeden Tag ein Stück – jede Stunde bringt Vorsprung."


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


def _tint(hex_color, f):
    """Farbe um den Anteil f in Richtung Weiß aufhellen (für Flächen)."""
    c = HexColor(hex_color)
    return Color(c.red + (1 - c.red) * f, c.green + (1 - c.green) * f, c.blue + (1 - c.blue) * f)


def _chart(d, width, height):
    col = colors()
    s = d["series"]
    dr = Drawing(width, height)
    lp = LinePlot()
    lp.x, lp.y, lp.width, lp.height = 34, 34, width - 44, height - 60
    # Tageswerte (x = Tag im Kita-Jahr), Achse nur an den Monatsanfängen beschriftet
    dd = s["daily"]
    pts = lambda key: [(i, v) for i, v in enumerate(dd[key]) if v is not None]  # noqa: E731
    soll, ist, proj = pts("soll"), pts("ist"), pts("proj")
    # grünes Band über dem blauen Bereich: Fläche unter "geleistet" grün, darüber (in Zeichenreihenfolge)
    # die Fläche unter "geleistet ohne Stunden über dem Soll" hellblau – sichtbar bleibt oben ein grünes Band
    base = pts("base") if s.get("ahead_total") else []
    # ReportLab schließt Füllflächen am rechten Achsenende – daher reine Flächen-Reihen (ohne Linie), die am
    # heutigen Tag senkrecht auf die Achse fallen
    fills = [ist + [(ist[-1][0], 0)], base + [(base[-1][0], 0)]] if base and len(ist) > 1 else []
    proj_base = pts("proj_base") if base else []
    # Reihenfolge: Plan, Flächen grün/hellblau (optional), geleistet, Hochrechnungen (optional), Punkt "heute"
    lp.data = ([soll] + fills + [ist or [(0, 0)]] + ([proj] if len(proj) > 1 else [])
               + ([proj_base] if len(proj) > 1 and len(proj_base) > 1 else []) + ([ist[-1:]] if ist else []))
    i_ist = 1 + len(fills)
    i_proj = i_ist + 1
    lp.lines[0].strokeColor = HexColor("#8a96a3")
    lp.lines[0].strokeDashArray = [4, 3]
    lp.lines[0].strokeWidth = 1.5
    lp.lines[i_ist].strokeColor = HexColor(col["primary"])
    lp.lines[i_ist].strokeWidth = 3
    if ist:  # Punkt beim heutigen Stand (sichtbar auch, solange es nur einen Tag gibt)
        i_dot = len(lp.data) - 1
        lp.lines[i_dot].strokeColor = None
        lp.lines[i_dot].symbol = makeMarker("FilledCircle", size=4, fillColor=HexColor(col["primary"]),
                                            strokeColor=HexColor(col["primary"]))
    ticks = dict(dd["ticks"])
    lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = 0, len(dd["soll"]) - 1
    lp.xValueAxis.valueSteps = sorted(ticks)
    lp.xValueAxis.labelTextFormat = lambda v: ticks.get(int(round(v)), "")
    lp.xValueAxis.labels.fontSize = 7
    lp.xValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.valueMin = 0
    lp.yValueAxis.labels.fontSize = 7
    lp.yValueAxis.labelTextFormat = lambda v: fmt_h(v)
    # Flächen in Zeichenreihenfolge: erst grün (bis "geleistet"), darüber hellblau (bis zur Untergrenze)
    for k, color in enumerate((_tint(col["green"], 0.55), _tint(col["primary"], 0.8)) if fills else ()):
        lp.lines[1 + k].inFill = True
        lp.lines[1 + k].fillColor = color
        lp.lines[1 + k].strokeColor = None
    if len(proj) > 1:
        lp.lines[i_proj].strokeColor = HexColor(col["primary"])
        lp.lines[i_proj].strokeDashArray = [2, 2]
        lp.lines[i_proj].strokeWidth = 1.5
    has_proj_base = len(proj) > 1 and len(proj_base) > 1
    if has_proj_base:  # Hochrechnung der Stunden ohne Überschuss (Untergrenze des grünen Bandes)
        lp.lines[i_proj + 1].strokeColor = _tint(col["primary"], 0.45)
        lp.lines[i_proj + 1].strokeDashArray = [2, 2]
        lp.lines[i_proj + 1].strokeWidth = 1.5
    dr.add(lp)
    leg = Legend()
    leg.x, leg.y = 40, height - 10
    leg.alignment = "right"
    leg.columnMaximum = 1
    leg.fontSize = 8
    leg.fontName = "Helvetica"
    leg.dx, leg.dy = 14, 3
    leg.colorNamePairs = [(HexColor(col["primary"]), "geleistet (kumuliert)"), (lp.lines[0].strokeColor, "Plan (kumuliert)")]
    if fills:
        leg.colorNamePairs.append((_tint(col["green"], 0.55), "davon über dem Soll"))
    if len(proj) > 1:
        leg.colorNamePairs.append((HexColor(col["primary"]), "Hochrechnung"))
    if has_proj_base:
        leg.colorNamePairs.append((_tint(col["primary"], 0.45), "Hochrechnung ohne Überschuss"))
        leg.columnMaximum = 2  # zwei Zeilen, sonst reicht die Breite nicht
    cols = -(-len(leg.colorNamePairs) // leg.columnMaximum)
    leg.deltax = min(150, (width - 50) / cols)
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
    _draw_headline(c, W / 2, y - 14 * mm, head, _fit(c, head, "Helvetica-Bold", 22, inner), white)
    sub = summary_subline(d)
    _text(c, W / 2, y - 23 * mm, sub, _fit(c, sub, "Helvetica", 12, inner), "Helvetica", white, "center")
    _text(c, W / 2, y - 29.5 * mm, STATUS[d["status"]][0], 10, "Helvetica-Bold", white, "center")
    y -= box_h + 8 * mm

    # ---- Kennzahlen
    kpis = [(fmt_h(d["total"]), "Stunden geleistet"),
            (fmt_h(d["soll_bisher"]), "Plan bis heute" + (" (abzgl. Übertrag)" if d["carry"] else "")),
            (fmt_h(d["soll"]), "Jahresziel" + (" (abzgl. Übertrag)" if d["carry"] else "")),
            (fmt_h(d["remaining"]), "noch bis zum Jahresziel")]
    if d["series"]["forecast_pct"] is not None:
        kpis.append((f'{d["series"]["forecast_pct"]} %', "Hochrechnung zum Jahresende"))
    if d["carry"]:
        kpis.append((fmt_h(d["carry"]), "Übertrag aus dem Vorjahr"))
    kw = (W - 2 * M - (len(kpis) - 1) * 4 * mm) / len(kpis)
    lines = max(len(simpleSplit(l, "Helvetica", 8, kw - 6 * mm)) for _v, l in kpis)
    kh = max(20 * mm, 15.5 * mm + lines * 8 * 1.35 + 1.5 * mm)  # Höhe wächst mit der längsten Beschriftung
    for i, (v, l) in enumerate(kpis):
        x = M + i * (kw + 4 * mm)
        c.setFillColor(HexColor("#f3f5f8"))
        c.roundRect(x, y - kh, kw, kh, 3 * mm, fill=1, stroke=0)
        _text(c, x + kw / 2, y - 10 * mm, v, 18, "Helvetica-Bold", text, "center")
        _wrap(c, x + 3 * mm, y - 15.5 * mm, l, kw - 6 * mm, 8, color=HexColor("#555555"))
    y -= kh + 8 * mm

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
    # Diagrammhöhe aus dem Platz, den der Rest der Seite braucht (Familien, Tätigkeiten-Hinweis, Kita-Hinweis, Fuß)
    below = 27 * mm  # "Stand der Familien": Überschrift, Balken, Legende
    if ahead_text(d["ahead"]):
        below += 6 * mm
    if d.get("with_tasks", True):
        below += (5 * mm + len(simpleSplit(SCAN_TODAY, "Helvetica-Bold", 9.5, bw)) * 9.5 * 1.35 + 4 * mm
                  if d["free"]["count"] else 8 * mm)
    if note:
        below += len(simpleSplit(note, "Helvetica-Bold", 11, bw - 10 * mm)[:5]) * 5.2 * mm + 9 * mm
    ch = min(62 * mm, max(30 * mm, y - 12 * mm - below - (M + 16 * mm)))
    renderPDF.draw(_chart(d, W - 2 * M, ch), c, M, y - ch - 2 * mm)
    y -= ch + 10 * mm

    # ---- Familien nach Ampel (anonym)
    _text(c, M, y, "Stand der Familien", 11, "Helvetica-Bold")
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
    if ahead_text(d["ahead"]):  # Familien über dem Soll
        _text(c, M, y, ahead_text(d["ahead"]), _fit(c, ahead_text(d["ahead"]), "Helvetica-Bold", 10.5, bw),
              "Helvetica-Bold", HexColor(col["green"]))
        y -= 6 * mm
    fr = d["free"]
    if fr["count"] and d.get("with_tasks", True):
        txt = free_text(fr["count"]) + " – Übersicht auf der nächsten Seite."
        _text(c, M, y, txt, 10.5, "Helvetica-Bold", primary)
        y -= 5 * mm
        y = _wrap(c, M, y, SCAN_TODAY, bw, 9.5, font="Helvetica-Bold", color=text)
        y -= 4 * mm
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
    """Offene Tätigkeiten als Abreißzettel im Querformat: oben die Kopfleiste (bleibt am Aushang),
    darunter hängen die Tätigkeiten als senkrechte Streifen mit QR-Code. Die gestrichelten Schnittlinien
    laufen vom unteren Seitenrand bis zur gepunkteten Abreißlinie. So viele Seiten wie nötig."""
    col = colors()
    primary, text, grey = HexColor(col["primary"]), HexColor(col["text"]), HexColor("#555555")
    PW, PH = landscape(A4)
    per_page = 6
    fr = free_summary(kita.id, published_only=True)
    m = 12 * mm
    strip_w = (PW - 2 * m) / per_page
    qr = min(34 * mm, strip_w - 8 * mm)
    pages = [tasks[i:i + per_page] for i in range(0, len(tasks), per_page)]

    for pno, chunk in enumerate(pages, start=1):
        c.setPageSize((PW, PH))
        # ---- Kopfleiste (bleibt am Aushang hängen)
        y = PH - m
        title = "Offene Tätigkeiten" + (f" ({pno}/{len(pages)})" if len(pages) > 1 else "")
        _text(c, m, y - 8 * mm, title, 22, "Helvetica-Bold", primary)
        _text(c, m, y - 14 * mm, f"{kita.name} · Stand {date.today().strftime('%d.%m.%Y')} · {fr['count']} frei"
              + (f", zusammen ca. {fmt_h(fr['hours'])} Stunden" if fr["hours"] else ""), 10, color=grey)
        bw = PW - 2 * m
        ty = _wrap(c, m, y - 20 * mm, "Streifen abreißen, QR-Code mit dem Handy scannen, Tätigkeit in der Elternstunden-App "
                   "übernehmen und nach Erledigung dort die Stunden eintragen. Wer zuerst übernimmt, bekommt die Aufgabe. "
                   "Bitte noch am selben Tag scannen – nicht übernommene Aufgaben werden am nächsten Tag wieder ausgehängt.",
                   bw, 9.5, color=text)
        hint = ("Wichtig: Die QR-Codes funktionieren nur, wenn Sie auf Ihrem Handy vorher einmal Ihren persönlichen "
                "QR-Code gescannt haben. Alle offenen Tätigkeiten finden Sie auch direkt in der App unter „Tätigkeiten“.")
        lines = simpleSplit(hint, "Helvetica-Bold", 9, bw - 8 * mm)
        hh = len(lines) * 4.2 * mm + 2.5 * mm
        top_h = ty - 1 * mm
        c.setFillColor(HexColor(col["yellow"]))
        c.rect(m, top_h - hh, 1.6 * mm, hh, fill=1, stroke=0)
        ly = top_h - 4 * mm
        for line in lines:
            _text(c, m + 4.5 * mm, ly, line, 9, "Helvetica-Bold", text)
            ly -= 4.2 * mm
        tear_y = top_h - hh - 7 * mm            # gepunktete Abreißlinie
        _text(c, PW - m, tear_y + 2 * mm, "Vorbereiten: an den gestrichelten Linien von unten bis zur gepunkteten Linie "
              "einschneiden", 7.5, color=HexColor("#777777"), align="right")
        _text(c, m, tear_y + 2 * mm, "Dieser Aushang enthält keine Angaben zu einzelnen Familien.", 7.5, color=HexColor("#999999"))

        # ---- Streifen
        n = len(chunk)
        x_end = m + n * strip_w
        for i, t in enumerate(chunk):
            x0 = m + i * strip_w
            inner_x, inner_w = x0 + 2 * mm, strip_w - 4 * mm
            top, bot = tear_y - 2 * mm, m
            c.setFillColor(HexColor("#f3f5f8"))
            c.roundRect(inner_x, bot, inner_w, top - bot, 2.5 * mm, fill=1, stroke=0)
            yy = top - 3 * mm
            if t.tags:  # Gruppenfarben als Balken oben, nebeneinander aufgeteilt
                seg = (inner_w - 6 * mm) / len(t.tags)
                for j, tg in enumerate(t.tags):
                    c.setFillColor(HexColor(tg.color))
                    c.roundRect(inner_x + 3 * mm + j * seg, yy - 2 * mm, seg - (0.8 * mm if j < len(t.tags) - 1 else 0),
                                2 * mm, 1 * mm, fill=1, stroke=0)
                yy -= 5 * mm
            tx, tw = inner_x + 3 * mm, inner_w - 6 * mm
            for line in simpleSplit(t.title, "Helvetica-Bold", 11.5, tw)[:3]:
                _text(c, tx, yy - 4 * mm, line, 11.5, "Helvetica-Bold", text)
                yy -= 5 * mm
            yy -= 1.5 * mm
            if t.estimated_hours:
                _text(c, tx, yy - 3.5 * mm, f"ca. {fmt_h(t.estimated_hours)} Stunden", 9, "Helvetica-Bold", primary)
                yy -= 4.5 * mm
            if t.due_date:
                _text(c, tx, yy - 3.5 * mm, f"bis {t.due_date.strftime('%d.%m.%Y')}", 9, "Helvetica-Bold", primary)
                yy -= 4.5 * mm
            if t.tags:
                _text(c, tx, yy - 3.5 * mm, "nur für:", 8, color=grey)
                yy -= 4.5 * mm
                cx = tx
                for tg in t.tags:
                    cw = min(tw, c.stringWidth(tg.name, "Helvetica-Bold", 7.5) + 4.5 * mm)
                    if cx + cw > tx + tw:
                        cx, yy = tx, yy - 5.2 * mm
                    c.setFillColor(HexColor(tg.color))
                    c.roundRect(cx, yy - 4.5 * mm, cw, 4.4 * mm, 2.2 * mm, fill=1, stroke=0)
                    _text(c, cx + cw / 2, yy - 3.2 * mm, tg.name, 7.5, "Helvetica-Bold", HexColor(tg.text_color), "center")
                    cx += cw + 1.2 * mm
                yy -= 6.5 * mm
            qr_y = bot + 12 * mm  # darunter der Hinweis, noch heute zu scannen
            if t.description:  # so viele Zeilen, wie bis zum QR-Code passen
                desc = simpleSplit(t.description.replace("\n", " "), "Helvetica", 8, tw)
                room = int((yy - 2 * mm - (qr_y + qr + 3 * mm)) / (3.6 * mm))
                for k, line in enumerate(desc[:max(0, room)]):
                    if k == room - 1 and len(desc) > room:
                        line = line.rstrip()[:-1] + "…"
                    _text(c, tx, yy - 3 * mm, line, 8, color=grey)
                    yy -= 3.6 * mm
            renderPDF.draw(_qr(f"{base_url}/app/taetigkeiten/{t.id}", qr), c, x0 + (strip_w - qr) / 2, qr_y)
            _text(c, x0 + strip_w / 2, bot + 8 * mm, "Bitte heute noch scannen!", _fit(c, "Bitte heute noch scannen!",
                  "Helvetica-Bold", 7.5, tw, 6), "Helvetica-Bold", primary, "center")
            ly = bot + 5 * mm
            for line in simpleSplit("Sonst hängt die Aufgabe morgen wieder aus.", "Helvetica", 6.5, tw)[:2]:
                _text(c, x0 + strip_w / 2, ly, line, 6.5, color=grey, align="center")
                ly -= 2.6 * mm

        # ---- Linien: gepunktete Abreißlinie, gestrichelte Schnittlinien bis zum unteren Seitenrand
        c.saveState()
        c.setStrokeColor(HexColor("#666666"))
        c.setLineWidth(0.8)
        c.setDash(1, 2.5)
        c.line(m, tear_y, x_end, tear_y)
        c.setDash(4, 3)
        for i in range(n + 1):
            x = m + i * strip_w
            c.line(x, tear_y, x, 0)
            c.setFillColor(white)
            c.rect(x - 2.6 * mm, 1.5 * mm, 5.2 * mm, 7 * mm, fill=1, stroke=0)
            c.saveState()
            c.translate(x, 7.5 * mm)
            c.rotate(-90)                    # Klingen zeigen nach oben, entlang der Schnittlinie
            _scissors(c, 0, 0, 5.5 * mm)
            c.restoreState()
        c.restoreState()
        if pno < len(pages):
            c.showPage()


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
            c.setPageSize(A4)              # nach den Querformat-Seiten wieder Hochformat
            task_pages += c.getPageNumber() - before
            pages += 1
    if not pages:
        _text(c, W / 2, H / 2, "Für die Auswahl liegen keine Familien vor.", 14, align="center")
        c.showPage()
    c.save()
    if info is not None:
        info.update(task_pages=task_pages, open_tasks=n_tasks, with_tasks=with_tasks)
    return buf.getvalue()
