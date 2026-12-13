"""Email alert endpoints: subscribe, confirm, unsubscribe.

Double opt-in: the first alert for an address sends a confirmation email, and nothing else is sent
until the link is clicked. Every alert email has an unsubscribe link. (Canada's anti-spam law, CASL,
expects both.)
"""
from __future__ import annotations

import re
import time
from collections import defaultdict, deque
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import Form
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator, model_validator

try:
    from . import emails
    from .db import FREQUENCIES, MAX_ALERTS_PER_EMAIL, get_db
    from .mailer import get_mailer
except ImportError:          # inside the Docker image (flat layout)
    import emails
    from db import FREQUENCIES, MAX_ALERTS_PER_EMAIL, get_db
    from mailer import get_mailer

router = APIRouter(prefix="/alerts", tags=["alerts"])
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

# a few signups per address per hour is plenty; this stops someone scripting the form
RATE = 10
_hits: dict[str, deque] = defaultdict(deque)


def _rate_limit(key: str) -> None:
    q, t = _hits[key], time.time()
    while q and t - q[0] > 3600:
        q.popleft()
    if len(q) >= RATE:
        raise HTTPException(429, "Too many alert requests. Try again in an hour.")
    q.append(t)


class AlertRequest(BaseModel):
    email: str = Field(..., max_length=254, examples=["you@example.com"])
    appid: int = Field(..., examples=[1245620])
    kind: Literal["sale", "atl", "below"] = Field(
        "sale", description="sale: any discount · atl: only at its all-time low · below: under target_price")
    target_price: float | None = Field(None, gt=0, examples=[40.0])
    frequency: Literal["instant", "weekly", "monthly", "instant_weekly"] = Field(
        "instant", description="instant: email when it happens · weekly/monthly: a summary of all your games instead "
                               "· instant_weekly: both. Set on your first alert; change it later from the Manage link.")

    @field_validator("email")
    @classmethod
    def valid_email(cls, v: str) -> str:
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("That doesn't look like an email address.")
        return v

    @model_validator(mode="after")
    def target_needed(self):
        if self.kind == "below" and self.target_price is None:
            raise ValueError("Set target_price for a 'below' alert.")
        if self.kind != "below":
            self.target_price = None
        else:
            self.target_price = round(self.target_price, 2)
        return self


@router.post("", status_code=202, summary="Get an email when a game goes on sale")
def create_alert(req: AlertRequest, request: Request):
    """Creates an alert. The first time an address is used, we email it a confirmation link first."""
    try:
        from .app import store
    except ImportError:
        from app import store
    _rate_limit(f"ip:{request.client.host if request.client else 'x'}")
    _rate_limit(f"email:{req.email}")

    g = store.game(req.appid)
    if g is None:
        raise HTTPException(404, "No tracked Steam game with that app id.")
    db = get_db()
    person, new_person = db.ensure_person(req.email, req.frequency)
    freq_note = ""
    if not new_person and FREQUENCIES[req.frequency] != (person["instant"], person["summary"]):
        freq_note = (f" You're set to {emails.frequency_text(person['instant'], person['summary'])}; "
                     "change that from the Manage link in any of our emails.")
    existing = db.find_active(req.email, req.appid, req.kind, req.target_price)
    if existing:
        if existing["confirmed"]:
            return {"status": "already_set", "message": "You already have this alert." + freq_note}
        sub = dict(existing)
    else:
        if db.count_active(req.email) >= MAX_ALERTS_PER_EMAIL:
            raise HTTPException(409, f"That address already has {MAX_ALERTS_PER_EMAIL} alerts. Remove some first.")
        trusted = db.email_confirmed_before(req.email)
        sub = db.add(req.email, req.appid, g["name"], req.kind, req.target_price, confirmed=trusted)
        if trusted:
            return {"status": "alert_set",
                    "message": f"Done. Added {g['name']} to your alerts." + freq_note}
    try:
        get_mailer().send(sub["email"], *emails.confirmation(sub, person))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, "Couldn't send the confirmation email. Try again in a bit.") from e
    return {"status": "check_your_email",
            "message": f"Check {req.email} for a confirmation link. Nothing is sent until you click it."}


@router.get("/confirm", response_class=HTMLResponse, include_in_schema=False)
def confirm(token: str = Query(..., max_length=64)):
    db = get_db()
    sub = db.by_token(token)
    if not sub or not db.confirm(token):
        return HTMLResponse(emails.page("Link expired", "This alert was removed or the link is wrong. "
                                        "You can set a new one from any game page."), status_code=404)
    cond = emails.condition(sub["kind"], sub["target_price"])
    return emails.page("Alert confirmed",
                       f"We'll email you when <b>{emails.html.escape(sub['game'])}</b> {cond}. "
                       f"Every email has a one-click unsubscribe.",
                       emails.game_url(sub["appid"]), "Back to the game")


@router.get("/manage", response_class=HTMLResponse, include_in_schema=False)
def manage(token: str = Query(..., max_length=64), saved: bool = False):
    db = get_db()
    p = db.person_by_token(token)
    if not p:
        return HTMLResponse(emails.page("Link expired", "This link doesn't match any alerts."), status_code=404)
    return emails.manage_page(p, db.subs_for(p["email"]), saved)


@router.post("/manage", response_class=HTMLResponse, include_in_schema=False)
def manage_save(token: str = Form(..., max_length=64), instant: bool = Form(False),
                summary: Literal["none", "weekly", "monthly"] = Form("none")):
    db = get_db()
    if not db.set_prefs(token, instant, summary):
        return HTMLResponse(emails.page("Link expired", "This link doesn't match any alerts."), status_code=404)
    p = db.person_by_token(token)
    return emails.manage_page(p, db.subs_for(p["email"]), saved=True)


@router.get("/unsubscribe-all", response_class=HTMLResponse, include_in_schema=False)
def unsubscribe_all(token: str = Query(..., max_length=64)):
    db = get_db()
    p = db.person_by_token(token)
    if not p:
        return HTMLResponse(emails.page("Already gone", "There's nothing to unsubscribe from."), status_code=404)
    db.unsubscribe_person(token)
    return emails.page("Unsubscribed", f"All alerts and summaries for {emails.html.escape(p['email'])} are off. "
                       "We won't email you again.")


@router.get("/unsubscribe", response_class=HTMLResponse, include_in_schema=False)
def unsubscribe(token: str = Query(..., max_length=64), all: bool = False):  # noqa: A002
    db = get_db()
    sub = db.by_token(token)
    if not sub:
        return HTMLResponse(emails.page("Already gone", "There's no alert for this link."), status_code=404)
    n = db.unsubscribe(token, everything=all)
    if all:
        return emails.page("Unsubscribed", f"All alerts for {emails.html.escape(sub['email'])} are off. "
                           "We won't email you again.")
    return emails.page("Alert removed",
                       f"No more emails about <b>{emails.html.escape(sub['game'])}</b>."
                       + (f' <a href="{emails.unsub_url(token, True)}">Turn off all alerts</a> instead?' if n else ""))
