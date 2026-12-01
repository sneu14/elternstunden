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


# ---------------------------------------------------------------- Betrag für Eltern

AMOUNT_FROM_KEY = "AMOUNT_FROM"
MONTH_NAMES = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
               "November", "Dezember"]


def amount_from():
    """Ab wann Eltern den Betrag sehen (Eltern-App, Status-Mail, Ausdruck):
    "off" = nie, None = ab der Hälfte des Kita-Jahres (Standard), 0–11 = ab diesem Monat des Kita-Jahres."""
    if "amount_from" not in g:
        row = db.session.get(Setting, AMOUNT_FROM_KEY)
        v = row.value if row else None
        g.amount_from = "off" if v == "off" else (int(v) if v and v.isdigit() and int(v) < 12 else None)
    return g.amount_from


def save_amount_from(value):
    value = (value or "").strip()
    if value != "off" and not (value.isdigit() and int(value) < 12):
        raise ValueError("Ungültige Auswahl.")
    db.session.merge(Setting(key=AMOUNT_FROM_KEY, value=value))
    db.session.commit()
    g.pop("amount_from", None)


def amount_from_choices(start_month):
    """Auswahlliste: [(Wert, Bezeichnung)] – "nicht anzeigen" und die zwölf Monate ab Beginn des Kita-Jahres."""
    out = [("off", "nicht anzeigen (Beträge ausgeschaltet)")]
    for i in range(12):
        name = MONTH_NAMES[(start_month - 1 + i) % 12]
        out.append((str(i), f"von Beginn an ({name})" if i == 0 else f"ab {name}"))
    return out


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
    try:
        slide = max(3, min(300, int(stored.get("SLIDE_SECONDS") or 10)))
    except ValueError:
        slide = 10
    return {"token": stored.get("TOKEN") or None, "note": stored.get("NOTE") or "",
            "tasks": stored.get("TASKS", "1") == "1", "slide_seconds": slide}


def set_dashboard_token(token):
    """Neuen Link-Code setzen (alter Link wird ungültig) oder mit None deaktivieren."""
    db.session.merge(Setting(key="DASHBOARD_TOKEN", value=token or ""))
    db.session.commit()


def save_dashboard_options(note, tasks, slide_seconds=None):
    db.session.merge(Setting(key="DASHBOARD_NOTE", value=(note or "").strip()[:300]))
    db.session.merge(Setting(key="DASHBOARD_TASKS", value="1" if tasks else "0"))
    if slide_seconds is not None:
        db.session.merge(Setting(key="DASHBOARD_SLIDE_SECONDS", value=str(max(3, min(300, int(slide_seconds))))))
    db.session.commit()


# ---- Zeitplan (Container "scheduler"): Monatsversand und Buchung der festen Tätigkeiten
SCHEDULE_KEYS = {"mail": "SCHEDULE_MAIL_CRON", "fixed": "SCHEDULE_FIXED_CRON", "backup": "SCHEDULE_BACKUP_CRON"}
FIXED_CRON_DEFAULT = "5 0 * * *"   # täglich 00:05 (pro Monat nur einmal gebucht)
BACKUP_CRON_DEFAULT = "30 2 * * *"  # täglich 02:30
OFF = "aus"                          # automatische Sicherung abgeschaltet


def cron_trigger(expr):
    """CronTrigger zum Ausdruck (Minute Stunde Tag Monat Wochentag) in der Zeitzone der App; ValueError bei Fehlern."""
    from apscheduler.triggers.cron import CronTrigger
    expr = " ".join((expr or "").split())
    if len(expr.split(" ")) != 5:
        raise ValueError("bitte genau fünf Felder angeben: Minute Stunde Tag Monat Wochentag")
    return CronTrigger.from_crontab(expr, timezone=current_app.config["TIMEZONE"])


def schedule_config():
    """Aktueller Zeitplan: {'mail': cron, 'fixed': cron, 'backup': cron oder "aus"}."""
    defaults = {"mail": current_app.config["MAIL_CRON"], "fixed": FIXED_CRON_DEFAULT, "backup": BACKUP_CRON_DEFAULT}
    out = {}
    for k, key in SCHEDULE_KEYS.items():
        row = db.session.get(Setting, key)
        out[k] = row.value if row and row.value else defaults[k]
    return out


def save_schedule(mail, fixed, backup=None):
    """Prüft und speichert die Ausdrücke; ValueError mit verständlicher Meldung bei ungültigen Angaben.
    Sicherung: leer oder "aus" schaltet die automatische Sicherung ab; None = unverändert."""
    values = {}
    items = [("mail", "Monatsversand", mail), ("fixed", "Buchung feste Tätigkeiten", fixed)]
    if backup is not None:
        items.append(("backup", "Automatische Sicherung", backup))
    for k, label, expr in items:
        expr = " ".join((expr or "").split())
        if k == "backup" and expr.lower() in ("", OFF):
            values[k] = OFF
            continue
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
    if expr == OFF:
        return []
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


# ---- Betriebseinstellungen, die früher nur in der .env standen (jetzt in der Oberfläche) ----
# In der .env bleiben nur URL (DOMAIN), Geheimnisse und Werte, die vor dem Start feststehen müssen
# (Datenbank, Zeitzone, Worker). Ist ein Wert hier noch nicht gespeichert, gilt weiter .env bzw. Standard.
RUNTIME_PREFIX = "CFG_"
RUNTIME_FIELDS = {
    # E-Mail-Versand
    "SMTP_HOST": {"group": "mail", "label": "SMTP-Server", "kind": "str", "max": 255,
                  "help": "z.B. smtp.example.org – leer = kein Mailversand"},
    "SMTP_PORT": {"group": "mail", "label": "Port", "kind": "int", "min": 1, "max": 65535},
    "SMTP_SECURITY": {"group": "mail", "label": "Verschlüsselung", "kind": "choice",
                      "choices": {"starttls": "STARTTLS (meist Port 587)", "ssl": "SSL/TLS (meist Port 465)",
                                  "none": "keine (nur im internen Netz)"}},
    "SMTP_USER": {"group": "mail", "label": "Benutzername", "kind": "str", "max": 255},
    "SMTP_PASSWORD": {"group": "mail", "label": "Passwort", "kind": "password", "max": 255},
    "MAIL_FROM": {"group": "mail", "label": "Absender", "kind": "str", "max": 255, "required": True,
                  "help": "z.B. Kita Sonnenschein <kita@example.org>"},
    "MAIL_REPLY_TO": {"group": "mail", "label": "Antwortadresse (optional)", "kind": "str", "max": 255},
    # Sicherheit & Limits
    "RATE_LIMIT_PER_MINUTE": {"group": "limits", "label": "Anfragen pro Minute und IP-Adresse", "kind": "int",
                              "min": 30, "max": 100000},
    "LOGIN_FAILS_PER_IP": {"group": "limits", "label": "Fehlgeschlagene Admin-Anmeldungen pro IP (15 Min.)",
                           "kind": "int", "min": 1, "max": 1000},
    "LOGIN_FAILS_PER_USER": {"group": "limits", "label": "Fehlgeschlagene Anmeldungen pro Benutzer (1 Std.)",
                             "kind": "int", "min": 1, "max": 1000},
    "TOKEN_FAILS_PER_IP": {"group": "limits", "label": "Ungültige QR-Codes/Links pro IP (1 Std.)", "kind": "int",
                           "min": 1, "max": 1000},
    "FAMILY_SUBMITS_PER_HOUR": {"group": "limits", "label": "Einträge einer Familie pro Stunde", "kind": "int",
                                "min": 1, "max": 1000},
    "FAMILY_MAX_PENDING": {"group": "limits", "label": "Offene (ungeprüfte) Einträge pro Familie", "kind": "int",
                           "min": 1, "max": 10000},
    "TASK_MAX_BOOKED": {"group": "limits", "label": "Gleichzeitig übernommene Tätigkeiten pro Familie", "kind": "int",
                        "min": 1, "max": 100},
    "TASK_ACTIONS_PER_HOUR": {"group": "limits", "label": "Tätigkeiten übernehmen/zurückgeben pro Familie (1 Std.)",
                              "kind": "int", "min": 1, "max": 1000},
    "MAIL_ACTIONS_PER_10MIN": {"group": "limits", "label": "Manuelle Mails pro Admin (10 Min.)", "kind": "int",
                               "min": 1, "max": 1000},
    "FAMILY_COOKIE_DAYS": {"group": "limits", "label": "Anmeldung der Eltern gültig (Tage)", "kind": "int",
                           "min": 1, "max": 800, "help": "So lange bleibt ein Handy nach dem Scannen angemeldet."},
    # Info-Dashboard / Zeitplan
    "BOARD_REFRESH_SECONDS": {"group": "board", "label": "Aktualisierung des Info-Dashboards (Sekunden)",
                              "kind": "int", "min": 30, "max": 3600},
    "MAIL_CATCHUP_DAYS": {"group": "schedule", "label": "Monatsversand nachholen bis (Tage nach dem Termin)",
                          "kind": "int", "min": 0, "max": 28,
                          "help": "Lief der Server zum Versandtermin nicht, wird beim Start bis zu so vielen Tagen "
                                  "danach nachgeholt."},
    "BACKUP_KEEP_DAYS": {"group": "schedule", "label": "Automatische Sicherungen aufbewahren (Tage)",
                         "kind": "int", "min": 1, "max": 3650,
                         "help": "Ältere Sicherungsdateien im Sicherungsverzeichnis werden nach jeder Sicherung gelöscht."},
}


def _runtime_stored():
    cache = getattr(g, "_runtime_cfg", None) if g else None
    if cache is None:
        rows = Setting.query.filter(Setting.key.like(RUNTIME_PREFIX + "%")).all()
        cache = {r.key[len(RUNTIME_PREFIX):]: r.value for r in rows if r.value is not None}
        try:
            g._runtime_cfg = cache
        except RuntimeError:  # außerhalb eines App-Kontexts nicht zwischenspeichern
            pass
    return cache


def runtime(key):
    """Wert einer Betriebseinstellung: in der Oberfläche gespeichert, sonst .env bzw. Standard."""
    field = RUNTIME_FIELDS[key]
    stored = _runtime_stored().get(key)
    if stored is None:
        return current_app.config[key]
    return int(stored) if field["kind"] == "int" else stored


def runtime_source(key):
    """Woher der aktuelle Wert stammt: "admin" (Oberfläche), "env" (.env) oder "default"."""
    import os
    if key in _runtime_stored():
        return "admin"
    return "env" if os.environ.get(key) else "default"


class RuntimeConfig:
    """Wie app.config lesbar; Betriebseinstellungen kommen aus der Oberfläche, alles andere aus app.config."""

    def __getitem__(self, key):
        return runtime(key) if key in RUNTIME_FIELDS else current_app.config[key]

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default


def runtime_config():
    return RuntimeConfig()


def save_runtime(group, form):
    """Felder einer Gruppe prüfen und speichern. ValueError mit verständlicher Meldung bei Fehlern."""
    values = {}
    for key, f in RUNTIME_FIELDS.items():
        if f["group"] != group or (key not in form and key + "_clear" not in form):
            continue  # nicht im Formular: unverändert lassen
        raw = (form.get(key) or "").strip()
        if f["kind"] == "password":
            if form.get(key + "_clear") == "1":
                values[key] = ""
            elif raw:
                values[key] = raw[:f.get("max", 255)]
            continue  # leer = bisheriges Passwort behalten
        if f["kind"] == "int":
            try:
                n = int(raw)
            except ValueError:
                raise ValueError(f"{f['label']}: bitte eine ganze Zahl angeben.") from None
            if not f["min"] <= n <= f["max"]:
                raise ValueError(f"{f['label']}: erlaubt sind {f['min']} bis {f['max']}.")
            values[key] = str(n)
        elif f["kind"] == "choice":
            if raw not in f["choices"]:
                raise ValueError(f"{f['label']}: ungültige Auswahl.")
            values[key] = raw
        else:
            if len(raw) > f.get("max", 255):
                raise ValueError(f"{f['label']}: höchstens {f['max']} Zeichen.")
            if f.get("required") and not raw:
                raise ValueError(f"{f['label']}: bitte angeben.")
            values[key] = raw
    for key, v in values.items():
        db.session.merge(Setting(key=RUNTIME_PREFIX + key, value=v))
    db.session.commit()
    if g:
        g.pop("_runtime_cfg", None)
    return values
