"""Email alerts: signup, double opt-in, the daily job, unsubscribe. SQLite + a fake mailer, no network."""
import json
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from api import alerts as alerts_mod
from api.db import AlertDB, set_db
from api.mailer import ConsoleMailer, set_mailer
from api.notify import run
from api.store import Store

ELDEN = 1245620


def write_data(folder, status="forecast", price=79.99, cut=0):
    (folder / "games").mkdir(exist_ok=True)
    (folder / "index.json").write_text(json.dumps({
        "as_of": date.today().isoformat(), "shards": 64, "history_epoch": "2016-01-01", "events": [],
        "games": [[ELDEN, "ELDEN RING", "s" if status == "on_sale" else "f"]]}))
    g = {"id": ELDEN, "name": "ELDEN RING", "price": price, "regular": 79.99, "lowest_ever": 47.99,
         "deepest_ever": 40, "history": [], "status": status, "verdict": status if status == "on_sale" else "wait",
         "reasons": [], "sales_recorded": 10}
    if status == "on_sale":
        g["cut_now"] = cut
    (folder / "games" / f"{ELDEN % 64:02d}.json").write_text(json.dumps({str(ELDEN): g}))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    write_data(tmp_path)
    import api.app as appmod
    store = Store(data_dir=str(tmp_path), ttl=0)
    monkeypatch.setattr(appmod, "store", store)
    set_db(AlertDB(f"sqlite:///{tmp_path / 'alerts.db'}"))
    mailer = ConsoleMailer()
    set_mailer(mailer)
    alerts_mod._hits.clear()
    yield {"client": TestClient(appmod.app), "mailer": mailer, "store": store, "dir": tmp_path}
    set_db(None)
    set_mailer(None)


def token_from(mail):
    return re.search(r"token=([\w-]+)", mail["text"]).group(1)


def test_signup_needs_confirmation_then_alert_fires_once(env):
    c, mailer = env["client"], env["mailer"]
    r = c.post("/alerts", json={"email": "Me@Example.com ", "appid": ELDEN, "kind": "sale"})
    assert r.status_code == 202 and r.json()["status"] == "check_your_email"
    assert mailer.outbox[0]["to"] == "me@example.com" and "Confirm" in mailer.outbox[0]["subject"]

    # not confirmed yet: the job sends nothing, even on sale
    write_data(env["dir"], "on_sale", 47.99, 40)
    assert run(env["store"])["emails_sent"] == 0

    assert c.get(f"/alerts/confirm?token={token_from(mailer.outbox[0])}").status_code == 200
    assert run(env["store"])["emails_sent"] == 1
    assert "ELDEN RING: All-time low" == mailer.outbox[-1]["subject"]
    assert run(env["store"])["emails_sent"] == 0              # same sale: no repeat

    write_data(env["dir"], "forecast", 79.99)               # back to full price: re-arms
    assert run(env["store"])["rearmed"] == 1
    write_data(env["dir"], "on_sale", 59.99, 25)
    assert run(env["store"])["emails_sent"] == 1


def test_second_alert_for_a_confirmed_address_skips_confirmation(env):
    c, mailer = env["client"], env["mailer"]
    c.post("/alerts", json={"email": "a@b.co", "appid": ELDEN, "kind": "sale"})
    c.get(f"/alerts/confirm?token={token_from(mailer.outbox[0])}")
    r = c.post("/alerts", json={"email": "a@b.co", "appid": ELDEN, "kind": "below", "target_price": 50})
    assert r.json()["status"] == "alert_set" and len(mailer.outbox) == 1
    assert c.post("/alerts", json={"email": "a@b.co", "appid": ELDEN, "kind": "sale"}).json()["status"] == "already_set"


def test_below_and_atl_conditions(env):
    c, mailer = env["client"], env["mailer"]
    c.post("/alerts", json={"email": "a@b.co", "appid": ELDEN, "kind": "atl"})
    c.get(f"/alerts/confirm?token={token_from(mailer.outbox[0])}")
    c.post("/alerts", json={"email": "a@b.co", "appid": ELDEN, "kind": "below", "target_price": 60})
    write_data(env["dir"], "on_sale", 59.99, 25)            # under target, but not the all-time low
    run(env["store"])
    assert mailer.outbox[-1]["subject"] == "ELDEN RING: Under your $60.00 target"
    write_data(env["dir"], "on_sale", 47.99, 40)            # now both match: one email, two items
    run(env["store"])
    assert mailer.outbox[-1]["subject"] == "2 of your games have news"


def test_unsubscribe(env):
    c, mailer = env["client"], env["mailer"]
    c.post("/alerts", json={"email": "a@b.co", "appid": ELDEN, "kind": "sale"})
    tok = token_from(mailer.outbox[0])
    c.get(f"/alerts/confirm?token={tok}")
    assert c.get(f"/alerts/unsubscribe?token={tok}&all=1").status_code == 200
    write_data(env["dir"], "on_sale", 47.99, 40)
    assert run(env["store"])["emails_sent"] == 0


def test_validation(env):
    c = env["client"]
    assert c.post("/alerts", json={"email": "nope", "appid": ELDEN}).status_code == 422
    assert c.post("/alerts", json={"email": "a@b.co", "appid": ELDEN, "kind": "below"}).status_code == 422
    assert c.post("/alerts", json={"email": "a@b.co", "appid": 999}).status_code == 404
    assert c.get("/alerts/confirm?token=bogus").status_code == 404


def test_rate_limit(env):
    c = env["client"]
    codes = [c.post("/alerts", json={"email": f"x{i}@b.co", "appid": ELDEN}).status_code for i in range(12)]
    assert codes.count(429) == 2


# ---------------------------------------------------------------- frequency
def person_token(mail):
    return re.search(r"manage\?token=([\w-]+)", mail["text"]).group(1)


def test_weekly_summary_instead_of_instant(env):
    from datetime import datetime, timedelta, timezone
    c, mailer, store = env["client"], env["mailer"], env["store"]
    c.post("/alerts", json={"email": "w@b.co", "appid": ELDEN, "kind": "sale", "frequency": "weekly"})
    c.get(f"/alerts/confirm?token={token_from(mailer.outbox[0])}")
    write_data(env["dir"], "on_sale", 47.99, 40)
    t0 = datetime.now(timezone.utc)
    r = run(store, now=t0)
    assert r["emails_sent"] == 0 and r["summaries_sent"] == 1          # no instant email, one summary
    assert mailer.outbox[-1]["subject"] == "Your week in Steam prices: 1 of 1 on sale"
    assert "ELDEN RING: $47.99" in mailer.outbox[-1]["text"]
    assert run(store, now=t0 + timedelta(days=3))["summaries_sent"] == 0
    assert run(store, now=t0 + timedelta(days=7))["summaries_sent"] == 1


def test_manage_page_changes_frequency_and_signup_cannot(env):
    c, mailer, store = env["client"], env["mailer"], env["store"]
    c.post("/alerts", json={"email": "m@b.co", "appid": ELDEN, "kind": "sale"})
    c.get(f"/alerts/confirm?token={token_from(mailer.outbox[0])}")
    write_data(env["dir"], "on_sale", 47.99, 40)
    run(store)                                                          # instant email, with a Manage link
    ptok = person_token(mailer.outbox[-1])

    # someone else submitting the form with this address can't switch the settings
    r = c.post("/alerts", json={"email": "m@b.co", "appid": ELDEN, "kind": "atl", "frequency": "monthly"})
    assert "You're set to instant alerts" in r.json()["message"]

    page = c.get(f"/alerts/manage?token={ptok}")
    assert page.status_code == 200 and "ELDEN RING" in page.text
    saved = c.post("/alerts/manage", data={"token": ptok, "summary": "monthly"})   # instant unticked
    assert "Saved." in saved.text
    write_data(env["dir"], "on_sale", 39.99, 50)                       # a new, deeper sale
    r = run(store)
    assert r["emails_sent"] == 0 and r["summaries_sent"] == 1          # no instant email now, monthly summary instead


def test_unsubscribe_everything_stops_summaries(env):
    c, mailer, store = env["client"], env["mailer"], env["store"]
    c.post("/alerts", json={"email": "u@b.co", "appid": ELDEN, "kind": "sale", "frequency": "instant_weekly"})
    c.get(f"/alerts/confirm?token={token_from(mailer.outbox[0])}")
    write_data(env["dir"], "on_sale", 47.99, 40)
    r = run(store)
    assert r["emails_sent"] == 1 and r["summaries_sent"] == 1
    assert c.get(f"/alerts/unsubscribe-all?token={person_token(mailer.outbox[-1])}").status_code == 200
    write_data(env["dir"], "forecast", 79.99); run(store)
    write_data(env["dir"], "on_sale", 39.99, 50)
    from datetime import datetime, timedelta, timezone
    r = run(store, now=datetime.now(timezone.utc) + timedelta(days=8))
    assert r["emails_sent"] == 0 and r["summaries_sent"] == 0
