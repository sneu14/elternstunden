# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Sebastian Neu
import secrets
from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


def utcnow():
    return datetime.now(timezone.utc)


def new_token():
    return secrets.token_urlsafe(32)


class AdminUser(db.Model):
    __tablename__ = "admin_user"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)

    role_row = db.relationship("UserRole", uselist=False, cascade="all, delete-orphan", back_populates="user")
    passkeys = db.relationship("AdminPasskey", cascade="all, delete-orphan", back_populates="user",
                               order_by="AdminPasskey.created_at")

    ROLES = {"admin": "Administration (alles)", "tasks": "Tätigkeiten (+ Stunden zugeordneter Gruppen)"}

    # Gruppen, deren Stunden ein Benutzer mit eingeschränkter Rolle sehen und freigeben darf
    tags = db.relationship("Tag", secondary="admin_user_tag", back_populates="admin_users", order_by="Tag.name")

    @property
    def role(self):
        """"admin" (Standard, auch für bestehende Konten) oder "tasks"."""
        return self.role_row.role if self.role_row else "admin"

    @role.setter
    def role(self, value):
        if value == "admin":
            self.role_row = None
        else:
            self.role_row = self.role_row or UserRole()
            self.role_row.role = value

    @property
    def is_full_admin(self):
        return self.role == "admin"

    @property
    def review_tag_ids(self):
        """None = alle Familien (volle Administration); sonst die IDs der zugeordneten Gruppen (ggf. leer)."""
        return None if self.is_full_admin else {t.id for t in self.tags}

    @property
    def can_review(self):
        """Darf Stunden sehen und freigeben – volle Administration oder mindestens eine zugeordnete Gruppe."""
        return self.is_full_admin or bool(self.tags)


class AdminPasskey(db.Model):
    """Passkey (WebAuthn-Zugangsschlüssel) eines Admin-Benutzers. Gespeichert wird nur der öffentliche Schlüssel."""
    __tablename__ = "admin_passkey"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("admin_user.id", ondelete="CASCADE"), nullable=False, index=True)
    credential_id = db.Column(db.LargeBinary, unique=True, nullable=False)
    public_key = db.Column(db.LargeBinary, nullable=False)
    sign_count = db.Column(db.Integer, nullable=False, default=0)
    transports = db.Column(db.String(200))
    name = db.Column(db.String(80), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    last_used_at = db.Column(db.DateTime(timezone=True))

    user = db.relationship("AdminUser", back_populates="passkeys")


class UserRole(db.Model):
    """Eingeschränkte Rolle eines Benutzers. Kein Eintrag = volle Administration."""
    __tablename__ = "user_role"
    user_id = db.Column(db.Integer, db.ForeignKey("admin_user.id", ondelete="CASCADE"), primary_key=True)
    role = db.Column(db.String(20), nullable=False)

    user = db.relationship("AdminUser", back_populates="role_row")


class Kita(db.Model):
    __tablename__ = "kita"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    # Standard-Kontingent pro Familie und Kita-Jahr
    yearly_hours = db.Column(db.Numeric(6, 2), nullable=False, default=20)
    # Monat, in dem das Kita-Jahr beginnt (1-12, Standard: September)
    year_start_month = db.Column(db.Integer, nullable=False, default=9)
    contact_email = db.Column(db.String(255))
    # Wie viele Tage rückwirkend Eltern Stunden eintragen dürfen (None = Standard 21)
    entry_days_back = db.Column(db.Integer)
    # Rückstand, der beim Jahresabschluss höchstens ins nächste Kita-Jahr übertragen wird (None/0 = keiner)
    max_carry_deficit = db.Column(db.Numeric(6, 2))

    DEFAULT_ENTRY_DAYS_BACK = 21

    @property
    def carry_limit(self):
        return float(self.max_carry_deficit or 0)

    @property
    def days_back(self):
        return self.entry_days_back if self.entry_days_back is not None else self.DEFAULT_ENTRY_DAYS_BACK

    families = db.relationship("Family", back_populates="kita", order_by="Family.name")
    years = db.relationship("KitaYear", back_populates="kita", cascade="all, delete-orphan",
                            order_by="KitaYear.start_year")
    periods = db.relationship("KitaPeriod", back_populates="kita", cascade="all, delete-orphan",
                              order_by="KitaPeriod.start_year")


def the_kita():
    """Die Kita dieser Instanz (eine Instanz verwaltet genau eine Kita)."""
    return Kita.query.order_by(Kita.id).first()


class KitaYear(db.Model):
    """Einstellungen pro Kita-Jahr (z.B. Betrag pro fehlender Stunde)."""
    __tablename__ = "kita_year"
    __table_args__ = (db.UniqueConstraint("kita_id", "start_year"),)
    id = db.Column(db.Integer, primary_key=True)
    kita_id = db.Column(db.Integer, db.ForeignKey("kita.id", ondelete="CASCADE"), nullable=False)
    start_year = db.Column(db.Integer, nullable=False)  # Kita-Jahr 2025/26 -> 2025
    hourly_rate = db.Column(db.Numeric(8, 2), nullable=False, default=0)  # Euro pro fehlender Stunde

    kita = db.relationship("Kita", back_populates="years")


class Asset(db.Model):
    """Hochgeladene Dateien (z.B. Logo), in der DB gespeichert -> kein zusätzliches Volume nötig."""
    __tablename__ = "asset"
    key = db.Column(db.String(64), primary_key=True)
    mimetype = db.Column(db.String(64), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Slide(db.Model):
    """Foto für die Diashow der Tätigkeiten-Anzeige. Beim Hochladen verkleinert, als JPEG ohne Metadaten gespeichert."""
    __tablename__ = "slide"
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.LargeBinary, nullable=False)
    width = db.Column(db.Integer)
    height = db.Column(db.Integer)
    position = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)


class RateEvent(db.Model):
    """Ereignisse für Rate-Limits (Fehlversuche, Einreichungen, Mailversand) – über alle Worker hinweg."""
    __tablename__ = "rate_event"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(200), nullable=False, index=True)
    ts = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class KitaPeriod(db.Model):
    """Abweichender Beginn eines Kita-Jahres (sonst: 1. des Standard-Startmonats der Kita)."""
    __tablename__ = "kita_period"
    __table_args__ = (db.UniqueConstraint("kita_id", "start_year"),)
    id = db.Column(db.Integer, primary_key=True)
    kita_id = db.Column(db.Integer, db.ForeignKey("kita.id", ondelete="CASCADE"), nullable=False)
    start_year = db.Column(db.Integer, nullable=False)  # Kita-Jahr 2025/26 -> 2025
    start_date = db.Column(db.Date, nullable=False)

    kita = db.relationship("Kita", back_populates="periods")


class KitaClosing(db.Model):
    """Jahresabschluss eines Kita-Jahres: dabei werden die Überträge ins Folgejahr gebildet."""
    __tablename__ = "kita_closing"
    __table_args__ = (db.UniqueConstraint("kita_id", "start_year"),)
    id = db.Column(db.Integer, primary_key=True)
    kita_id = db.Column(db.Integer, db.ForeignKey("kita.id", ondelete="CASCADE"), nullable=False)
    start_year = db.Column(db.Integer, nullable=False)
    closed_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    closed_by = db.Column(db.String(80))
    families = db.Column(db.Integer)       # Anzahl Familien mit Übertrag
    hours = db.Column(db.Numeric(9, 2))    # Summe der übertragenen Stunden


task_tag = db.Table(
    "task_tag",
    db.Column("task_id", db.Integer, db.ForeignKey("task.id", ondelete="CASCADE"), primary_key=True),
    db.Column("tag_id", db.Integer, db.ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True),
)


class Task(db.Model):
    """Zu erledigende Tätigkeit, die eine Familie übernehmen kann.

    Sichtbarkeit für Familien: nur offene Tätigkeiten ihrer Kita (oder ohne Kita), die keiner Gruppe
    zugeordnet sind oder mindestens einer Gruppe der Familie. Übernommene sieht nur die Familie selbst.
    """
    __tablename__ = "task"
    OPEN, BOOKED, DONE = "open", "booked", "done"
    STATUS_LABELS = {OPEN: "offen", BOOKED: "übernommen", DONE: "erledigt"}

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(1000))
    kita_id = db.Column(db.Integer, db.ForeignKey("kita.id", ondelete="CASCADE"))  # None = alle Kitas
    estimated_hours = db.Column(db.Numeric(5, 2))
    due_date = db.Column(db.Date)
    visible_from = db.Column(db.Date)  # für Familien erst ab diesem Tag sichtbar (None = sofort)
    status = db.Column(db.String(10), nullable=False, default=OPEN, index=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id", ondelete="SET NULL"), index=True)
    booked_at = db.Column(db.DateTime(timezone=True))
    done_at = db.Column(db.DateTime(timezone=True))
    work_entry_id = db.Column(db.Integer, db.ForeignKey("work_entry.id", ondelete="SET NULL"))
    created_by = db.Column(db.String(80))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    kita = db.relationship("Kita")
    family = db.relationship("Family")
    work_entry = db.relationship("WorkEntry")
    tags = db.relationship("Tag", secondary=task_tag, order_by="Tag.name", backref="tasks")

    @property
    def status_label(self):
        return self.STATUS_LABELS.get(self.status, self.status)

    @property
    def scheduled(self):
        """Noch nicht veröffentlicht: "sichtbar ab" liegt in der Zukunft."""
        from datetime import date
        return bool(self.visible_from and self.visible_from > date.today())

    @property
    def overdue(self):
        from datetime import date
        return bool(self.due_date and self.status != self.DONE and self.due_date < date.today())


class Setting(db.Model):
    """Globale, im Admin änderbare Einstellungen (Schlüssel/Wert)."""
    __tablename__ = "setting"
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(500))


# Zuordnung Familie <-> Gruppe (viele-zu-viele)
family_tag = db.Table(
    "family_tag",
    db.Column("family_id", db.Integer, db.ForeignKey("family.id", ondelete="CASCADE"), primary_key=True),
    db.Column("tag_id", db.Integer, db.ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True),
)

admin_user_tag = db.Table(
    "admin_user_tag",
    db.Column("user_id", db.Integer, db.ForeignKey("admin_user.id", ondelete="CASCADE"), primary_key=True),
    db.Column("tag_id", db.Integer, db.ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True),
)

# Farben für neu angelegte Gruppen (werden der Reihe nach vergeben)
TAG_PALETTE = ["#1e88e5", "#43a047", "#fb8c00", "#8e24aa", "#e53935", "#00897b",
               "#6d4c41", "#3949ab", "#c0ca33", "#d81b60", "#546e7a", "#fdd835"]


class Tag(db.Model):
    """Gruppe bzw. Tag mit Farbe, z.B. "Gartengruppe" (grün) oder "Vorstand" (blau)."""
    __tablename__ = "tag"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(40), unique=True, nullable=False)
    color = db.Column(db.String(7), nullable=False, default="#546e7a")
    description = db.Column(db.String(200))

    families = db.relationship("Family", secondary=family_tag, back_populates="tags")
    admin_users = db.relationship("AdminUser", secondary=admin_user_tag, back_populates="tags")

    @property
    def text_color(self):
        """Schwarz oder Weiß – je nachdem, was auf der Farbe besser lesbar ist."""
        try:
            r, g, b = (int(self.color[i:i + 2], 16) / 255 for i in (1, 3, 5))
        except (TypeError, ValueError):
            return "#ffffff"
        lum = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
        return "#000000" if 0.2126 * lum(r) + 0.7152 * lum(g) + 0.0722 * lum(b) > 0.4 else "#ffffff"


class Family(db.Model):
    __tablename__ = "family"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    parents = db.Column(db.String(255))
    children = db.Column(db.String(255))
    # mehrere Adressen durch Komma getrennt möglich
    email = db.Column(db.String(500))
    kita_id = db.Column(db.Integer, db.ForeignKey("kita.id"), nullable=False)
    # individuelles Kontingent (überschreibt das der Kita), None = Kita-Standard
    hours_override = db.Column(db.Numeric(6, 2))
    entry_date = db.Column(db.Date)  # Eintritt (anteiliges Soll)
    exit_date = db.Column(db.Date)   # Austritt (anteiliges Soll)
    active = db.Column(db.Boolean, nullable=False, default=True)
    send_mail = db.Column(db.Boolean, nullable=False, default=True)
    note = db.Column(db.Text)

    token = db.Column(db.String(64), unique=True, nullable=False, default=new_token)
    token_created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    kita = db.relationship("Kita", back_populates="families")
    tags = db.relationship("Tag", secondary=family_tag, back_populates="families", order_by="Tag.name")
    years = db.relationship("FamilyYear", back_populates="family", cascade="all, delete-orphan",
                            order_by="FamilyYear.start_year")
    entries = db.relationship(
        "WorkEntry", back_populates="family", cascade="all, delete-orphan",
        order_by="desc(WorkEntry.work_date)",
    )

    @property
    def yearly_hours(self):
        return float(self.hours_override if self.hours_override is not None else self.kita.yearly_hours)

    @property
    def email_list(self):
        return [e.strip() for e in (self.email or "").replace(";", ",").split(",") if e.strip()]

    def regenerate_token(self):
        self.token = new_token()
        self.token_created_at = utcnow()


class FamilyYear(db.Model):
    """Werte einer Familie pro Kita-Jahr, die unabhängig von den Einzel-Einträgen gespeichert werden.

    carry_in      Übertrag aus dem Vorjahr in dieses Kita-Jahr (None = kein Übertrag): positiv = Mehrstunden,
                  negativ = übernommener Rückstand (höchstens bis zur Grenze der Kita, im Vorjahr nicht abgerechnet).
    carry_manual  True = von Hand eingetragen (z.B. aus einem früheren System), hat immer Vorrang;
                  False = beim Jahresabschluss des Vorjahres gebildet.
    archived_done Summe freigegebener Stunden dieses Jahres, deren Einzel-Einträge gelöscht wurden.
    """
    __tablename__ = "family_year"
    __table_args__ = (db.UniqueConstraint("family_id", "start_year"),)
    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id", ondelete="CASCADE"), nullable=False, index=True)
    start_year = db.Column(db.Integer, nullable=False)
    carry_in = db.Column(db.Numeric(7, 2))
    carry_manual = db.Column(db.Boolean, nullable=False, default=False)
    archived_done = db.Column(db.Numeric(7, 2))
    note = db.Column(db.String(255))
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    family = db.relationship("Family", back_populates="years")


class WorkEntry(db.Model):
    __tablename__ = "work_entry"
    PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"

    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id", ondelete="CASCADE"), nullable=False, index=True)
    work_date = db.Column(db.Date, nullable=False, index=True)
    hours = db.Column(db.Numeric(5, 2), nullable=False)
    description = db.Column(db.String(500), nullable=False)
    person = db.Column(db.String(120))
    status = db.Column(db.String(10), nullable=False, default=PENDING, index=True)
    source = db.Column(db.String(10), nullable=False, default="family")  # family | admin
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    reviewed_at = db.Column(db.DateTime(timezone=True))
    reviewed_by = db.Column(db.String(80))
    review_note = db.Column(db.String(255))

    family = db.relationship("Family", back_populates="entries")

    STATUS_LABELS = {PENDING: "offen", APPROVED: "freigegeben", REJECTED: "abgelehnt"}

    @property
    def status_label(self):
        return self.STATUS_LABELS.get(self.status, self.status)

    @classmethod
    def suggestions(cls, family_id=None, limit=300):
        """Bisher verwendete Tätigkeiten für die Autovervollständigung, häufigste zuerst.
        Mit family_id nur die der Familie; automatische Buchungen fester Tätigkeiten ausgenommen."""
        q = db.session.query(cls.description, db.func.count(cls.id).label("n")).filter(
            cls.source != "auto", cls.status != cls.REJECTED)
        if family_id:
            q = q.filter(cls.family_id == family_id)
        rows = q.group_by(cls.description).order_by(db.desc("n"), cls.description).limit(limit).all()
        return [r[0] for r in rows]


class FixedTask(db.Model):
    """Feste Tätigkeit mit festem Stundensatz pro Monat (z.B. Hausmeisterdienst, Wäsche).
    Zugeordnete Familien bekommen die Stunden am Monatsanfang automatisch gutgeschrieben."""
    __tablename__ = "fixed_task"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(500))
    hours_per_month = db.Column(db.Numeric(5, 2), nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    assignments = db.relationship("FixedAssignment", back_populates="fixed_task", cascade="all, delete-orphan")


class FixedAssignment(db.Model):
    """Zuordnung einer festen Tätigkeit zu einer Familie; gebucht wird ab start_month (1. des Monats)."""
    __tablename__ = "fixed_assignment"
    __table_args__ = (db.UniqueConstraint("fixed_task_id", "family_id"),)
    id = db.Column(db.Integer, primary_key=True)
    fixed_task_id = db.Column(db.Integer, db.ForeignKey("fixed_task.id", ondelete="CASCADE"), nullable=False, index=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id", ondelete="CASCADE"), nullable=False, index=True)
    start_month = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    fixed_task = db.relationship("FixedTask", back_populates="assignments")
    family = db.relationship("Family", backref=db.backref("fixed_assignments", cascade="all, delete-orphan"))


class FixedBooking(db.Model):
    """Protokoll der automatischen Buchungen: je feste Tätigkeit, Familie und Monat höchstens einmal.
    Wird ein gebuchter Eintrag gelöscht, bleibt das Protokoll bestehen – der Monat wird nicht erneut gebucht."""
    __tablename__ = "fixed_booking"
    __table_args__ = (db.UniqueConstraint("fixed_task_id", "family_id", "month"),)
    id = db.Column(db.Integer, primary_key=True)
    fixed_task_id = db.Column(db.Integer, db.ForeignKey("fixed_task.id", ondelete="CASCADE"), nullable=False)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id", ondelete="CASCADE"), nullable=False, index=True)
    month = db.Column(db.Date, nullable=False)
    hours = db.Column(db.Numeric(5, 2), nullable=False)
    booked_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    fixed_task = db.relationship("FixedTask", backref=db.backref("bookings", cascade="all, delete-orphan"))
    family = db.relationship("Family", backref=db.backref("fixed_bookings", cascade="all, delete-orphan"))


class MailLog(db.Model):
    __tablename__ = "mail_log"
    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id", ondelete="SET NULL"))
    period_key = db.Column(db.String(7), index=True)  # z.B. "2026-10" für den Monatsversand
    recipients = db.Column(db.String(500))
    success = db.Column(db.Boolean, nullable=False)
    error = db.Column(db.Text)
    manual = db.Column(db.Boolean, default=False)
    sent_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    family = db.relationship("Family")
