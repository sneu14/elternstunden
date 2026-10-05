# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
import smtplib
import socket
import ssl
from datetime import date
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from flask import current_app, render_template

from .calc import MONTH_NAMES, active_families, compute_statuses
from .models import MailLog, WorkEntry, db
from .settings import colors, get_logo, mail_app_link, runtime_config


def error_text(e):
    """Übersetzt häufige SMTP-/Netzwerkfehler in verständliche deutsche Meldungen."""
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return "Anmeldung am Mailserver fehlgeschlagen (SMTP_USER/SMTP_PASSWORD prüfen)."
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return "Empfängeradresse vom Mailserver abgelehnt: " + ", ".join(e.recipients)
    if isinstance(e, smtplib.SMTPSenderRefused):
        return f"Absenderadresse vom Mailserver abgelehnt: {e.sender}"
    if isinstance(e, smtplib.SMTPNotSupportedError):
        return "Der Mailserver unterstützt diese Verbindungsart nicht (SMTP_SECURITY prüfen)."
    if isinstance(e, socket.gaierror):
        return "Mailserver nicht gefunden (SMTP_HOST prüfen)."
    if isinstance(e, ConnectionRefusedError):
        return "Verbindung zum Mailserver abgelehnt (SMTP_HOST/SMTP_PORT prüfen)."
    if isinstance(e, (TimeoutError, socket.timeout)):
        return "Zeitüberschreitung bei der Verbindung zum Mailserver."
    if isinstance(e, ssl.SSLError):
        return f"Verschlüsselungsfehler (SMTP_SECURITY/SMTP_PORT prüfen): {e}"
    if isinstance(e, smtplib.SMTPServerDisconnected):
        return "Der Mailserver hat die Verbindung unerwartet getrennt."
    if isinstance(e, smtplib.SMTPException):
        return f"Fehler des Mailservers: {e}"
    return str(e)


def smtp_send(recipients, subject, text_body, html_body=None, inline_images=None):
    """inline_images: [(cid, bytes, mimetype)] – werden als eingebettete Bilder an den HTML-Teil gehängt."""
    cfg = runtime_config()  # SMTP-Einstellungen aus der Oberfläche (sonst .env)
    if not cfg["SMTP_HOST"]:
        raise RuntimeError("Kein SMTP-Server eingetragen (Admin → E-Mail)")
    msg = EmailMessage()
    msg["From"] = cfg["MAIL_FROM"]
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=cfg["MAIL_FROM"].split("@")[-1].strip(">"))
    if cfg["MAIL_REPLY_TO"]:
        msg["Reply-To"] = cfg["MAIL_REPLY_TO"]
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
        html_part = msg.get_payload()[-1]
        for cid, data, mimetype in inline_images or []:
            maintype, subtype = mimetype.split("/", 1)
            html_part.add_related(data, maintype=maintype, subtype=subtype, cid=f"<{cid}>", disposition="inline")

    sec = cfg["SMTP_SECURITY"].lower()
    if sec == "ssl":
        server = smtplib.SMTP_SSL(cfg["SMTP_HOST"], cfg["SMTP_PORT"], context=ssl.create_default_context(), timeout=30)
    else:
        server = smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=30)
    with server:
        if sec == "starttls":
            server.starttls(context=ssl.create_default_context())
        if cfg["SMTP_USER"]:
            server.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        server.send_message(msg)


MAIL_LOGO_TYPES = {"image/png", "image/jpeg", "image/gif"}  # SVG/WebP können viele Mailprogramme nicht


def mail_logo():
    """Logo für die Mail (nur Rasterformate) oder None."""
    asset = get_logo()
    return asset if asset and asset.mimetype in MAIL_LOGO_TYPES else None


def render_status_mail(status, ref=None, logo_src=None, print_qr=None):
    """Betreff, Text- und HTML-Version der Status-Mail. print_qr: QR-Code (SVG) für den Ausdruck statt Link."""
    ref = ref or date.today()
    f = status.family
    entries = (WorkEntry.query
               .filter(WorkEntry.family_id == f.id,
                       WorkEntry.work_date >= status.period.start,
                       WorkEntry.work_date < status.period.end)
               .order_by(WorkEntry.work_date.desc()).all())
    ctx = dict(
        s=status, f=f, entries=entries, c=colors(), logo_src=logo_src,
        month_name=MONTH_NAMES[ref.month - 1], ref=ref,
        # ohne App-Link: Mail nur zur Information (Einstellung auf der E-Mail-Seite)
        app_url=f"{current_app.config['PUBLIC_BASE_URL']}/app/login/{f.token}" if mail_app_link() else None,
        privacy_url=f"{current_app.config['PUBLIC_BASE_URL']}/datenschutz",
        print_qr=print_qr,
    )
    subject = f"Elternstunden {f.kita.name}: Ihr Stand zum {ref.strftime('%d.%m.%Y')}"
    return subject, render_template("email/status.txt", **ctx), render_template("email/status.html", **ctx)


def send_status_mail(status, period_key=None, manual=False, ref=None):
    f = status.family
    recipients = f.email_list
    log = MailLog(family_id=f.id, period_key=period_key, recipients=", ".join(recipients), manual=manual)
    try:
        if not recipients:
            raise RuntimeError("keine E-Mail-Adresse hinterlegt")
        logo = mail_logo()
        subject, text, html = render_status_mail(status, ref, logo_src="cid:logo" if logo else None)
        smtp_send(recipients, subject, text, html,
                  inline_images=[("logo", logo.data, logo.mimetype)] if logo else None)
        log.success = True
    except Exception as e:  # noqa: BLE001 – Fehler landet im Log
        current_app.logger.exception("Mailversand an %s fehlgeschlagen", f.name)
        log.success = False
        log.error = error_text(e)
    db.session.add(log)
    db.session.commit()
    return log.success


def send_monthly(force=False, ref=None):
    """Versendet den Monatsstand an alle aktiven Familien (idempotent pro Monat).
    Vorher werden fällige feste Tätigkeiten gebucht, damit die Mail die Monatsstunden schon enthält."""
    from .fixed import book_fixed
    ref = ref or date.today()
    book_fixed(ref=ref)
    period_key = ref.strftime("%Y-%m")
    ok = fail = skipped = 0
    for s in compute_statuses(active_families(), ref):
        f = s.family
        if not f.send_mail or not f.email_list:
            skipped += 1
            continue
        if not force and MailLog.query.filter_by(family_id=f.id, period_key=period_key, success=True).first():
            skipped += 1
            continue
        if send_status_mail(s, period_key=period_key, ref=ref):
            ok += 1
        else:
            fail += 1
    current_app.logger.info("Monatsversand %s: %s ok, %s Fehler, %s übersprungen", period_key, ok, fail, skipped)
    return ok, fail, skipped
