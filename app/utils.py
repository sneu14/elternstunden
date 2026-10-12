# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo


class FormError(ValueError):
    pass


_DE_FOLD = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss"})


def de_key(text):
    """Sortierschlüssel nach deutscher Lexikon-Ordnung (DIN 5007-1): Umlaute wie ihr Grundbuchstabe,
    ß wie ss, Groß-/Kleinschreibung und Akzente egal – statt Zeichencode-Ordnung (Ä, Ö, Ü hinter Z)."""
    import unicodedata
    s = (text or "").casefold().translate(_DE_FOLD)
    base = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    return (base, (text or "").casefold())


def family_key(f):
    """Familien sortieren: Kita, dann Name (deutsche Ordnung)."""
    return (de_key(f.kita.name if f.kita else ""), de_key(f.name))


def parse_hours(value, required=True, max_value=24):
    value = (value or "").strip().replace(",", ".")
    if not value:
        if required:
            raise FormError("Bitte Stunden angeben.")
        return None
    # auch 1:30 (h:mm) erlauben
    if ":" in value:
        h, _, m = value.partition(":")
        try:
            dec = Decimal(int(h or 0)) + Decimal(int(m or 0)) / Decimal(60)
        except ValueError:
            raise FormError("Ungültige Stundenangabe.")
    else:
        try:
            dec = Decimal(value)
        except InvalidOperation:
            raise FormError("Ungültige Stundenangabe.")
    dec = dec.quantize(Decimal("0.01"))
    if dec <= 0 or (max_value and dec > max_value):
        raise FormError(f"Stunden müssen zwischen 0 und {max_value} liegen.")
    return dec


def parse_decimal(value, required=False, allow_negative=False):
    value = (value or "").strip().replace(",", ".")
    if not value:
        if required:
            raise FormError("Wert fehlt.")
        return None
    try:
        dec = Decimal(value).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise FormError(f"Ungültige Zahl: {value}")
    if dec < 0 and not allow_negative:
        raise FormError("Wert darf nicht negativ sein.")
    return dec


def parse_date(value, required=True):
    value = (value or "").strip()
    if not value:
        if required:
            raise FormError("Bitte ein Datum angeben.")
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    raise FormError(f"Ungültiges Datum: {value}")


def check_work_date(d, allow_future_days=0, max_days_back=3 * 365):
    if (d - date.today()).days > allow_future_days:
        raise FormError("Das Datum darf nicht in der Zukunft liegen.")
    if (date.today() - d).days > max_days_back:
        if max_days_back < 365:
            raise FormError(f"Stunden können nur für die letzten {max_days_back} Tage eingetragen werden "
                            f"(frühestens {(date.today() - timedelta(days=max_days_back)).strftime('%d.%m.%Y')}). "
                            "Ältere Stunden bitte bei der Kita melden.")
        raise FormError("Das Datum liegt zu weit in der Vergangenheit.")
    return d


def to_local(dt):
    """Zeitpunkt (in der DB als UTC gespeichert) in die eingestellte Zeitzone (TZ) umrechnen."""
    if dt is None:
        return None
    from flask import current_app
    tz = ZoneInfo(current_app.config.get("TIMEZONE") or "Europe/Berlin")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def now_local():
    return to_local(datetime.now(timezone.utc))
