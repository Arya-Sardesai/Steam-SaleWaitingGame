"""Alert subscriptions, stored in Postgres (or SQLite for local runs and tests).

    DATABASE_URL   postgresql://user:pass@host/db   (Neon, Supabase, …). Unset -> local SQLite file.

One row per (email, game, condition). Nothing else about the person is stored.
"""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timezone

from sqlalchemy import (Boolean, Column, DateTime, Float, Integer, MetaData, String, Table, and_,
                        create_engine, func, select, update)

metadata = MetaData()
subscriptions = Table(
    "alert_subscriptions", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("email", String(254), nullable=False, index=True),
    Column("appid", Integer, nullable=False, index=True),
    Column("game", String(300), nullable=False),
    Column("kind", String(10), nullable=False),            # sale | atl | below
    Column("target_price", Float),                          # only for kind = below
    Column("token", String(64), nullable=False, unique=True),
    Column("confirmed", Boolean, nullable=False, default=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("confirmed_at", DateTime(timezone=True)),
    Column("unsubscribed_at", DateTime(timezone=True)),
    Column("last_key", String(100)),                        # what we last emailed about, so each alert sends once
    Column("last_sent_at", DateTime(timezone=True)),
)

people = Table(
    "alert_people", metadata,                                # one row per email address: their settings
    Column("email", String(254), primary_key=True),
    Column("token", String(64), nullable=False, unique=True),  # secret for the Manage page
    Column("instant", Boolean, nullable=False, default=True),  # email as soon as an alert matches
    Column("summary", String(10), nullable=False, default="none"),  # none | weekly | monthly
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("last_summary_at", DateTime(timezone=True)),
)

MAX_ALERTS_PER_EMAIL = 25
FREQUENCIES = {"instant": (True, "none"), "weekly": (False, "weekly"), "monthly": (False, "monthly"),
               "instant_weekly": (True, "weekly")}


def now() -> datetime:
    return datetime.now(timezone.utc)


def _url(raw: str | None) -> str:
    if not raw:
        return "sqlite:///alerts.db"
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    if raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    return raw


class AlertDB:
    def __init__(self, url: str | None = None):
        self.url = _url(url if url is not None else os.getenv("DATABASE_URL"))
        self.engine = create_engine(self.url, pool_pre_ping=True, future=True)
        metadata.create_all(self.engine)

    @property
    def kind(self) -> str:
        return "postgres" if self.url.startswith("postgresql") else "sqlite"

    # ---------------------------------------------------------------- writes from the website
    def find_active(self, email: str, appid: int, kind: str, target: float | None):
        q = select(subscriptions).where(and_(
            subscriptions.c.email == email, subscriptions.c.appid == appid, subscriptions.c.kind == kind,
            subscriptions.c.unsubscribed_at.is_(None),
            (subscriptions.c.target_price == target) if target is not None else subscriptions.c.target_price.is_(None)))
        with self.engine.connect() as c:
            return c.execute(q).mappings().first()

    def count_active(self, email: str) -> int:
        q = select(func.count()).select_from(subscriptions).where(
            and_(subscriptions.c.email == email, subscriptions.c.unsubscribed_at.is_(None)))
        with self.engine.connect() as c:
            return c.execute(q).scalar_one()

    def email_confirmed_before(self, email: str) -> bool:
        q = select(func.count()).select_from(subscriptions).where(
            and_(subscriptions.c.email == email, subscriptions.c.confirmed.is_(True)))
        with self.engine.connect() as c:
            return c.execute(q).scalar_one() > 0

    def add(self, email: str, appid: int, game: str, kind: str, target: float | None, confirmed: bool) -> dict:
        row = {"email": email, "appid": appid, "game": game, "kind": kind, "target_price": target,
               "token": secrets.token_urlsafe(24), "confirmed": confirmed, "created_at": now(),
               "confirmed_at": now() if confirmed else None}
        with self.engine.begin() as c:
            row["id"] = c.execute(subscriptions.insert().values(**row)).inserted_primary_key[0]
        return row

    def by_token(self, token: str):
        with self.engine.connect() as c:
            return c.execute(select(subscriptions).where(subscriptions.c.token == token)).mappings().first()

    def confirm(self, token: str) -> bool:
        with self.engine.begin() as c:
            r = c.execute(update(subscriptions)
                          .where(and_(subscriptions.c.token == token, subscriptions.c.unsubscribed_at.is_(None)))
                          .values(confirmed=True, confirmed_at=func.coalesce(subscriptions.c.confirmed_at, now())))
            return r.rowcount > 0

    def unsubscribe(self, token: str, everything: bool = False) -> int:
        sub = self.by_token(token)
        if not sub:
            return 0
        return self._unsub(sub["email"], None if everything else token)

    def unsubscribe_person(self, person_token: str) -> int:
        p = self.person_by_token(person_token)
        return self._unsub(p["email"], None) if p else 0

    def _unsub(self, email: str, token: str | None) -> int:
        where = (subscriptions.c.email == email) if token is None else (subscriptions.c.token == token)
        with self.engine.begin() as c:
            n = c.execute(update(subscriptions).where(and_(where, subscriptions.c.unsubscribed_at.is_(None)))
                          .values(unsubscribed_at=now())).rowcount
            if token is None:                      # everything off: no summaries either
                c.execute(update(people).where(people.c.email == email).values(instant=False, summary="none"))
            return n

    # ---------------------------------------------------------------- per-person settings
    def person(self, email: str):
        with self.engine.connect() as c:
            return c.execute(select(people).where(people.c.email == email)).mappings().first()

    def person_by_token(self, token: str):
        with self.engine.connect() as c:
            return c.execute(select(people).where(people.c.token == token)).mappings().first()

    def ensure_person(self, email: str, frequency: str) -> tuple[dict, bool]:
        """Create the settings row on first use. Returns (person, created). Existing settings are never
        changed from here; that only happens through the Manage page, which needs the private token."""
        existing = self.person(email)
        if existing:
            return dict(existing), False
        instant, summary = FREQUENCIES[frequency]
        row = {"email": email, "token": secrets.token_urlsafe(24), "instant": instant, "summary": summary,
               "created_at": now()}
        with self.engine.begin() as c:
            c.execute(people.insert().values(**row))
        return row, True

    def set_prefs(self, token: str, instant: bool, summary: str) -> bool:
        with self.engine.begin() as c:
            return c.execute(update(people).where(people.c.token == token)
                             .values(instant=instant, summary=summary)).rowcount > 0

    def subs_for(self, email: str, confirmed_only: bool = False) -> list[dict]:
        cond = and_(subscriptions.c.email == email, subscriptions.c.unsubscribed_at.is_(None))
        if confirmed_only:
            cond = and_(cond, subscriptions.c.confirmed.is_(True))
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(select(subscriptions).where(cond).order_by(subscriptions.c.game)).mappings()]

    def all_people(self) -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(select(people)).mappings()]

    def summary_sent(self, email: str) -> None:
        with self.engine.begin() as c:
            c.execute(update(people).where(people.c.email == email).values(last_summary_at=now()))

    # ---------------------------------------------------------------- the daily job
    def active(self, instant_only: bool = False) -> list[dict]:
        cond = and_(subscriptions.c.confirmed.is_(True), subscriptions.c.unsubscribed_at.is_(None))
        q = select(subscriptions).where(cond)
        if instant_only:   # people with instant alerts on (or no settings row yet: the default is on)
            q = q.outerjoin(people, people.c.email == subscriptions.c.email).where(
                (people.c.instant.is_(True)) | (people.c.email.is_(None)))
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(q).mappings()]

    def set_last(self, sub_id: int, key: str | None, sent: bool) -> None:
        values = {"last_key": key}
        if sent:
            values["last_sent_at"] = now()
        with self.engine.begin() as c:
            c.execute(update(subscriptions).where(subscriptions.c.id == sub_id).values(**values))


_db: AlertDB | None = None


def get_db() -> AlertDB:
    global _db
    if _db is None:
        _db = AlertDB()
    return _db


def set_db(db: AlertDB | None) -> None:
    """For tests."""
    global _db
    _db = db
