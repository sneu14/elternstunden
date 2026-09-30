# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
"""Im Admin änderbare Einstellungen. Werte aus der Umgebung (.env) dienen als Vorgabe."""
import re

from flask import current_app, g
from markupsafe import Markup

from .models import Asset, Setting, db, utcnow

THRESHOLD_KEYS = ("THRESHOLD_GREEN", "THRESHOLD_YELLOW", "THRESHOLD_RED")

# Layout-Farben: Schlüssel -> (Bezeichnung, Vorgabe, CSS-Variable)
COLORS = {
    "primary": ("Hauptfarbe (Buttons, Links, Kopf der Eltern-App)", "#2b6cb0", "--primary"),
    "header": ("Kopfzeile Admin", "#1f3a5f", "--header"),
    "bg": ("Seitenhintergrund", "#f5f6f8", "--bg"),
    "text": ("Schriftfarbe", "#1f2933", "--text"),
    "green": ("Status grün", "#2e7d32", "--green"),
    "neutral": ("Status grau", "#607d8b", "--neutral"),
    "yellow": ("Status gelb", "#b7791f", "--yellow"),
    "red": ("Status rot", "#c62828", "--red"),
}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

LOGO_KEY = "logo"
LOGO_MAX_BYTES = 1024 * 1024
LOGO_TYPES = {"image/png": "PNG", "image/jpeg": "JPEG", "image/gif": "GIF", "image/webp": "WebP",
              "image/svg+xml": "SVG"}


def _stored(prefix):
    return {s.key[len(prefix):]: s.value for s in Setting.query.filter(Setting.key.like(prefix + "%"))}


# ---------------------------------------------------------------- Ampel

def thresholds():
    """Liefert die Ampel-Schwellen {green, yellow, red} (pro Request gecacht)."""
    if "thresholds" not in g:
        stored = {s.key: s.value for s in Setting.query.filter(Setting.key.in_(THRESHOLD_KEYS))}
        vals = {}
        for key in THRESHOLD_KEYS:
            try:
                vals[key] = float(stored[key])
            except (KeyError, TypeError, ValueError):
                vals[key] = float(current_app.config[key])
        g.thresholds = {"green": vals["THRESHOLD_GREEN"], "yellow": vals["THRESHOLD_YELLOW"],
                        "red": vals["THRESHOLD_RED"]}
    return g.thresholds


def save_thresholds(green, yellow, red):
    for key, val in zip(THRESHOLD_KEYS, (green, yellow, red)):
        db.session.merge(Setting(key=key, value=str(val)))
    db.session.commit()
    g.pop("thresholds", None)


# ---------------------------------------------------------------- Farben

def colors():
    """Aktuelle Layout-Farben {key: '#rrggbb'} (pro Request gecacht)."""
    if "colors" not in g:
        try:
            stored = _stored("COLOR_")
        except Exception:  # z.B. DB nicht erreichbar -> Fehlerseite trotzdem mit Standardfarben
            db.session.rollback()
            stored = {}
        g.colors = {k: (stored.get(k) if HEX.match(stored.get(k) or "") else default)
                    for k, (_, default, _) in COLORS.items()}
    return g.colors


def save_colors(values):
    for k, v in values.items():
        if k in COLORS and HEX.match(v or ""):
            db.session.merge(Setting(key="COLOR_" + k, value=v.lower()))
    db.session.commit()
    g.pop("colors", None)


def reset_colors():
    Setting.query.filter(Setting.key.like("COLOR_%")).delete(synchronize_session=False)
    db.session.commit()
    g.pop("colors", None)


def theme_css():
    """<style>-Block, der die CSS-Variablen aus style.css überschreibt."""
    c = colors()
    decl = ";".join(f"{COLORS[k][2]}:{v}" for k, v in c.items())
    return Markup(f"<style>:root{{{decl}}}</style>")


# ---------------------------------------------------------------- Logo

def detect_image_type(data):
    """Bildtyp anhand der Datei-Signatur (nicht des Dateinamens) ermitteln."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    head = data[:2048].lstrip().lower()
    if (head.startswith(b"<?xml") or head.startswith(b"<svg") or head.startswith(b"<!--")) and b"<svg" in data[:4096].lower():
        return "image/svg+xml"
    return None


def logo_info():
    """(mimetype, version) des Logos oder None – ohne die Bilddaten zu laden."""
    if "logo_info" not in g:
        try:
            row = db.session.query(Asset.mimetype, Asset.updated_at).filter(Asset.key == LOGO_KEY).first()
        except Exception:
            db.session.rollback()
            row = None
        g.logo_info = (row[0], int(row[1].timestamp())) if row else None
    return g.logo_info


def logo_url(external=False):
    info = logo_info()
    if not info:
        return None
    path = f"/logo?v={info[1]}"
    return current_app.config["PUBLIC_BASE_URL"] + path if external else path


def get_logo():
    return db.session.get(Asset, LOGO_KEY)


def save_logo(data, mimetype):
    asset = get_logo() or Asset(key=LOGO_KEY)
    asset.data, asset.mimetype, asset.updated_at = data, mimetype, utcnow()
    db.session.add(asset)
    db.session.commit()
    g.pop("logo_info", None)


def delete_logo():
    Asset.query.filter_by(key=LOGO_KEY).delete()
    db.session.commit()
    g.pop("logo_info", None)


# ---------------------------------------------------------------- Mail-Protokoll

MAIL_LOG_LIMIT_KEY = "MAIL_LOG_LIMIT"
MAIL_LOG_LIMIT_DEFAULT = 100


def mail_log_limit():
    """Anzahl der angezeigten Einträge im Mail-Protokoll (0 = alle)."""
    row = db.session.get(Setting, MAIL_LOG_LIMIT_KEY)
    try:
        return max(0, int(row.value)) if row else MAIL_LOG_LIMIT_DEFAULT
    except (TypeError, ValueError):
        return MAIL_LOG_LIMIT_DEFAULT


def save_mail_log_limit(n):
    db.session.merge(Setting(key=MAIL_LOG_LIMIT_KEY, value=str(int(n))))
    db.session.commit()


MAIL_APP_LINK_KEY = "MAIL_APP_LINK"


def mail_app_link():
    """Persönlichen Link zur Eltern-App in den Status-Mails anzeigen (Standard: ja).
    Aus = Mails nur zur Information, z.B. solange die Eltern-App noch nicht genutzt werden soll."""
    row = db.session.get(Setting, MAIL_APP_LINK_KEY)
    return row is None or row.value != "0"


def save_mail_app_link(enabled):
    db.session.merge(Setting(key=MAIL_APP_LINK_KEY, value="1" if enabled else "0"))
    db.session.commit()


# ---------------------------------------------------------------- Datenschutz

# Schlüssel -> (Bezeichnung, Vorgabe, mehrzeilig?)
PRIVACY_FIELDS = {
    "controller": ("Verantwortliche Stelle (Name und Anschrift)", "", True),
    "contact": ("Kontakt-E-Mail für Datenschutzanfragen", "", False),
    "dpo": ("Datenschutzbeauftragte/r (optional)", "", True),
    "retention": ("Speicherdauer / Löschung",
                  "Die Daten einer Familie werden gespeichert, solange ein Kind die Kita besucht. Nach dem Ausscheiden "
                  "und dem Abschluss des letzten Kita-Jahres (einschließlich einer ggf. fälligen Abrechnung) werden sie "
                  "gelöscht, spätestens nach 12 Monaten, sofern keine gesetzlichen Aufbewahrungspflichten entgegenstehen.",
                  True),
    "authority": ("Zuständige Aufsichtsbehörde (optional)", "", True),
    "extra": ("Zusätzliche Hinweise (optional)", "", True),
}
PRIVACY_MAX = 500


def privacy():
    stored = _stored("PRIVACY_")
    data = {k: (stored.get(k) if stored.get(k) is not None else default)
            for k, (_, default, _) in PRIVACY_FIELDS.items()}
    data["updated"] = stored.get("updated")
    return data


def save_privacy(values):
    from datetime import date
    for k in PRIVACY_FIELDS:
        v = (values.get(k) or "").strip().replace("\r\n", "\n")[:PRIVACY_MAX]
        db.session.merge(Setting(key="PRIVACY_" + k, value=v))
    db.session.merge(Setting(key="PRIVACY_updated", value=date.today().isoformat()))
    db.session.commit()


# ---------------------------------------------------------------- Info-Dashboard (öffentliche Anzeige per Link)

def dashboard_config():
    stored = _stored("DASHBOARD_")
    return {"token": stored.get("TOKEN") or None, "note": stored.get("NOTE") or "",
            "tasks": stored.get("TASKS", "1") == "1"}


def set_dashboard_token(token):
    """Neuen Link-Code setzen (alter Link wird ungültig) oder mit None deaktivieren."""
    db.session.merge(Setting(key="DASHBOARD_TOKEN", value=token or ""))
    db.session.commit()


def save_dashboard_options(note, tasks):
    db.session.merge(Setting(key="DASHBOARD_NOTE", value=(note or "").strip()[:300]))
    db.session.merge(Setting(key="DASHBOARD_TASKS", value="1" if tasks else "0"))
    db.session.commit()


# ---- Zeitplan (Container "scheduler"): Monatsversand und Buchung der festen Tätigkeiten
SCHEDULE_KEYS = {"mail": "SCHEDULE_MAIL_CRON", "fixed": "SCHEDULE_FIXED_CRON"}
FIXED_CRON_DEFAULT = "5 0 * * *"  # täglich 00:05 (pro Monat nur einmal gebucht)


def cron_trigger(expr):
    """CronTrigger zum Ausdruck (Minute Stunde Tag Monat Wochentag) in der Zeitzone der App; ValueError bei Fehlern."""
    from apscheduler.triggers.cron import CronTrigger
    expr = " ".join((expr or "").split())
    if len(expr.split(" ")) != 5:
        raise ValueError("bitte genau fünf Felder angeben: Minute Stunde Tag Monat Wochentag")
    return CronTrigger.from_crontab(expr, timezone=current_app.config["TIMEZONE"])


def schedule_config():
    """Aktueller Zeitplan: {'mail': cron, 'fixed': cron}; Voreinstellung aus MAIL_CRON bzw. täglich 00:05."""
    defaults = {"mail": current_app.config["MAIL_CRON"], "fixed": FIXED_CRON_DEFAULT}
    out = {}
    for k, key in SCHEDULE_KEYS.items():
        row = db.session.get(Setting, key)
        out[k] = row.value if row and row.value else defaults[k]
    return out


def save_schedule(mail, fixed):
    """Prüft und speichert beide Ausdrücke; ValueError mit verständlicher Meldung bei ungültigen Angaben."""
    values = {}
    for k, label, expr in (("mail", "Monatsversand", mail), ("fixed", "Buchung feste Tätigkeiten", fixed)):
        expr = " ".join((expr or "").split())
        try:
            cron_trigger(expr)
        except ValueError as e:
            detail = str(e) if "fünf Felder" in str(e) else (
                "erlaubt sind Minute 0–59, Stunde 0–23, Tag 1–31, Monat 1–12, Wochentag 0–6 bzw. mon–sun sowie * , - /")
            raise ValueError(f"{label}: ungültiger Cron-Ausdruck „{expr}“ – {detail}.") from None
        values[k] = expr
    for k, expr in values.items():
        db.session.merge(Setting(key=SCHEDULE_KEYS[k], value=expr))
    db.session.commit()
    return values


def next_runs(expr, n=3):
    """Die nächsten n Ausführungszeitpunkte (für die Anzeige in den Einstellungen)."""
    from datetime import datetime
    try:
        trig = cron_trigger(expr)
    except ValueError:
        return []
    out, prev = [], None
    now = datetime.now(trig.timezone)
    for _ in range(n):
        nxt = trig.get_next_fire_time(prev, prev or now)
        if not nxt:
            break
        out.append(nxt)
        prev = nxt
    return out
