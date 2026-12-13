"""The daily alert job: check every confirmed alert against today's prices and email the matches.

    python -m api.notify --data-dir site/data            # from the repo root
    python -m api.notify --data-dir site/data --dry-run  # show who would be emailed, send nothing

Runs in GitHub Actions right after each site deploy (see .github/workflows/send_alerts.yml).
Two kinds of email, set per person (see the Manage page):
  * instant alerts: one email per run listing every game that newly met its condition.
    Each alert fires once per sale and re-arms when the game goes back to full price.
  * weekly / monthly summaries: every game they watch, its price now, sale chance and all-time low.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

try:
    from . import emails
    from .db import get_db
    from .mailer import get_mailer
    from .store import Store
except ImportError:
    import emails
    from db import get_db
    from mailer import get_mailer
    from store import Store


def trigger(sub: dict, g: dict) -> tuple[str, str] | None:
    """(key, headline) if this alert's condition is met today, else None."""
    price, low = g.get("price"), g.get("lowest_ever")
    if price is None:
        return None
    on_sale = g.get("status") == "on_sale"
    at_low = on_sale and low is not None and price <= low + 0.005
    if sub["kind"] == "sale" and on_sale:
        return f"sale:{price}", ("All-time low" if at_low else f"On sale, −{g.get('cut_now', 0)}%")
    if sub["kind"] == "atl" and at_low:
        return f"atl:{price}", "All-time low"
    if sub["kind"] == "below" and sub["target_price"] is not None and price <= sub["target_price"]:
        return f"below:{price}", f"Under your ${sub['target_price']:.2f} target"
    return None


SUMMARY_EVERY = {"weekly": timedelta(days=7), "monthly": timedelta(days=28)}


def summary_due(person: dict, now: datetime) -> bool:
    every = SUMMARY_EVERY.get(person["summary"])
    if not every:
        return False
    last = person.get("last_summary_at")
    if last is None:
        return True                                   # first one goes out on the next run after signing up
    if last.tzinfo is None:                           # SQLite hands datetimes back without a timezone
        last = last.replace(tzinfo=timezone.utc)
    if person["summary"] == "monthly":
        return (now.year, now.month) != (last.year, last.month) and now - last >= every
    return now - last >= every - timedelta(hours=12)  # a little slack so the day doesn't drift


def next_sale(store: Store) -> dict | None:
    idx = store.index()
    today = date.fromisoformat(idx["as_of"])
    for e in idx.get("events", []):
        if date.fromisoformat(e["date"]) >= today and "sale" in e["name"].lower():
            return e
    return None


def run(store: Store, dry_run: bool = False, now: datetime | None = None) -> dict:
    db, mailer = get_db(), get_mailer()
    now = now or datetime.now(timezone.utc)
    to_send: dict[str, list] = defaultdict(list)
    rearmed = 0
    for sub in db.active(instant_only=True):
        g = store.game(sub["appid"])
        if not g:
            continue
        hit = trigger(sub, g)
        if hit is None:
            if sub["last_key"] and not dry_run:   # back to full price / above target: re-arm for next time
                db.set_last(sub["id"], None, sent=False)
                rearmed += 1
            continue
        key, headline = hit
        if key != sub["last_key"]:
            to_send[sub["email"]].append({"sub": sub, "game": g, "headline": headline, "key": key})

    sent = failed = 0
    for email, items in to_send.items():
        print(f"  {email}: " + ", ".join(f"{i['game']['name']} ({i['headline']})" for i in items))
        if dry_run:
            continue
        try:
            mailer.send(email, *emails.alert_digest(items, db.person(email)))
        except Exception as e:  # noqa: BLE001  one bad address shouldn't stop the rest
            print(f"    send failed: {e}")
            failed += 1
            continue
        for i in items:
            db.set_last(i["sub"]["id"], i["key"], sent=True)
        sent += 1
    # ---- weekly / monthly summaries
    summaries = 0
    upcoming = next_sale(store)
    for person in db.all_people():
        if not summary_due(person, now):
            continue
        subs = db.subs_for(person["email"], confirmed_only=True)
        rows = [{"sub": s, "game": store.game(s["appid"])} for s in subs]
        if not any(r["game"] for r in rows):
            continue
        print(f"  {person['email']}: {person['summary']} summary of {len(rows)} alert(s)")
        if dry_run:
            continue
        try:
            mailer.send(person["email"], *emails.summary_email(person, rows, store.index()["as_of"], upcoming))
        except Exception as e:  # noqa: BLE001
            print(f"    send failed: {e}")
            failed += 1
            continue
        db.summary_sent(person["email"])
        summaries += 1

    result = {"emails_sent": sent, "summaries_sent": summaries, "failed": failed,
              "people_matched": len(to_send), "rearmed": rearmed}
    print(f"Alerts: {result}{' (dry run)' if dry_run else ''}")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--data-dir", help="local site/data folder (default: the live site)")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    r = run(Store(data_dir=a.data_dir) if a.data_dir else Store(), a.dry_run)
    raise SystemExit(1 if r["failed"] and not (r["emails_sent"] or r["summaries_sent"]) else 0)
