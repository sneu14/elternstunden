# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
import time

import click
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from .models import AdminUser, db


def init_db(app, retries=30, check_config=True):
    """Wartet auf die Datenbank, legt Tabellen und ggf. den ersten Admin an."""
    if check_config:
        from .security import check_production_config
        check_production_config(app)
    with app.app_context():
        for i in range(retries):
            try:
                db.session.execute(text("SELECT 1"))
                break
            except OperationalError:
                db.session.rollback()
                app.logger.warning("Datenbank noch nicht erreichbar (%s/%s) ...", i + 1, retries)
                time.sleep(2)
        db.create_all()
        migrate_columns()
        from .models import Kita
        if not Kita.query.first():  # eine Instanz verwaltet genau eine Kita
            db.session.add(Kita(name=app.config["KITA_NAME"]))
            db.session.commit()
            print(f"Kita '{app.config['KITA_NAME']}' angelegt.")
        from .calc import ensure_first_year
        ensure_first_year()  # frühere Kita-Jahre (vor dem Start der Anwendung) werden nicht angezeigt
        # eine Kita pro Instanz: Tätigkeiten "für alle Kitas" (kita_id leer, Altbestand) der Kita zuordnen
        from .models import Task, the_kita
        k = the_kita()
        if k and Task.query.filter(Task.kita_id.is_(None)).update({"kita_id": k.id}, synchronize_session=False):
            db.session.commit()
        if not AdminUser.query.first():
            pw = app.config["ADMIN_PASSWORD"]
            if len(pw) < 10 or pw in ("bitte-aendern", "admin", "password"):
                raise SystemExit("Kein Admin vorhanden: bitte ein sicheres ADMIN_PASSWORD (mind. 10 Zeichen) setzen.")
            u = AdminUser(username=app.config["ADMIN_USERNAME"])
            u.set_password(pw)
            db.session.add(u)
            db.session.commit()
            print(f"Admin '{u.username}' angelegt.")


HELP = click.help_option("--help", "-h", help="Diese Hilfe anzeigen und beenden.")


# Neue Spalten in bestehenden Tabellen: (Tabelle, Spalte, SQL-Typ). create_all legt nur neue Tabellen an.
COLUMN_MIGRATIONS = [
    ("kita", "entry_days_back", "INTEGER"),
    ("task", "visible_from", "DATE"),
    ("kita", "max_carry_deficit", "NUMERIC(6, 2)"),
]


def migrate_columns():
    """Fehlende Spalten ergänzen (idempotent, PostgreSQL und SQLite)."""
    from sqlalchemy import inspect
    insp = inspect(db.engine)
    for table, column, ddl in COLUMN_MIGRATIONS:
        if table in insp.get_table_names() and column not in {c["name"] for c in insp.get_columns(table)}:
            db.session.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            print(f"Migration: Spalte {table}.{column} ergänzt.")
    db.session.commit()


def register(app):
    @app.cli.command("init-db")
    @HELP
    @click.option("--demo", is_flag=True,
                  help="Zusätzlich Beispieldaten laden (nur, solange noch keine Familien vorhanden sind).")
    def init_db_cmd(demo):
        """Tabellen anlegen und ersten Admin erstellen."""
        init_db(app)
        if demo:
            with app.app_context():
                from .models import Family
                if Family.query.first():
                    click.echo("Beispieldaten: übersprungen, es sind bereits Familien vorhanden.")
                else:
                    _load_demo()

    @app.cli.command("demo-data")
    @HELP
    def demo_data_cmd():
        """Beispieldaten laden: Familien, Gruppen, Tätigkeiten und Stunden über drei Kita-Jahre.
        Nur für eine Datenbank ohne Familien (zum Ausprobieren, nicht für den Echtbetrieb)."""
        _load_demo()

    def _load_demo():
        from .demo import DemoError, load_demo
        try:
            r = load_demo()
        except DemoError as e:
            raise click.ClickException(str(e)) from None
        click.echo(f"Beispieldaten geladen: {r['families']} Familien in {r['groups']} Gruppen, {r['entries']} Stundeneinträge "
                   f"({', '.join(r['years'])}), {r['tasks']} Tätigkeiten, {r['fixed']} feste Tätigkeiten, "
                   f"Überträge: {r['carry_pos']} positiv, {r['carry_neg']} negativ.")

    @app.cli.command("create-admin")
    @HELP
    @click.argument("username", metavar="BENUTZERNAME")
    @click.option("--password", prompt="Passwort", hide_input=True,
                  confirmation_prompt="Passwort wiederholen", help="Passwort (wird sonst abgefragt).")
    def create_admin(username, password):
        """Admin anlegen oder Passwort zurücksetzen."""
        if len(password) < 10:
            raise click.UsageError("Das Passwort muss mind. 10 Zeichen haben.")
        u = AdminUser.query.filter_by(username=username).first() or AdminUser(username=username)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f"Admin '{username}' gespeichert.")

    @app.cli.command("send-monthly")
    @HELP
    @click.option("--force", is_flag=True, help="Auch senden, wenn für diesen Monat schon versendet.")
    def send_monthly_cmd(force):
        """Monatliche Status-Mails jetzt versenden."""
        from .mailer import send_monthly
        ok, fail, skipped = send_monthly(force=force)
        click.echo(f"gesendet: {ok}, fehlgeschlagen: {fail}, übersprungen: {skipped}")

    @app.cli.command("book-fixed")
    @HELP
    def book_fixed_cmd():
        """Fällige Monatsstunden der festen Tätigkeiten jetzt buchen (pro Monat nur einmal)."""
        from .fixed import book_fixed
        click.echo(f"gebucht: {book_fixed()}")
