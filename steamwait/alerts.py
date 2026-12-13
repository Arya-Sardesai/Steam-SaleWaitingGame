"""Price alerts for your own watchlist, posted to Discord.

    python -m steamwait.alerts            # check the watchlist and post anything new
    python -m steamwait.alerts --dry-run  # print what it would post, send nothing

Runs after predict.py in the daily refresh. Reads today's forecasts from site/data.

Setup
  1. In Discord: Server Settings -> Integrations -> Webhooks -> New Webhook -> Copy URL.
  2. Add it to .env:   DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
  3. List games in alerts_watchlist.txt (repo root), one per line, by name or Steam app id:
         Hades II
         1145360
         # lines starting with # are ignored

Alerts (each sent once, not every day):
  * ALL-TIME LOW   on sale at the lowest price on record
  * ON SALE        on sale, but it has been cheaper before
  * LIKELY SOON    full price, with a 50%+ chance of a sale within 7 days
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request
from pathlib import Path

from api.store import Store

ROOT = Path(__file__).resolve().parent.parent
WATCHLIST = ROOT / "alerts_watchlist.txt"
SENT = ROOT / "data" / "state" / "alerts_sent.json"
SITE = "https://arya-sardesai.github.io/Steam-SaleWaitingGame/#/game/"
LIKELY_7D = 0.5


def load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def watchlist(store: Store) -> list[int]:
    if not WATCHLIST.exists():
        return []
    ids = []
    for line in WATCHLIST.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.isdigit():
            ids.append(int(line))
            continue
        hits = store.search(line, limit=1)
        if hits:
            ids.append(hits[0]["appid"])
        else:
            print(f"  not tracked: {line!r}")
    return list(dict.fromkeys(ids))


def alert_for(g: dict) -> tuple[str, str, str] | None:
    """(key, title, body) or None. The key makes each alert fire once."""
    url = SITE + str(g["id"])
    if g["status"] == "on_sale":
        low = g.get("lowest_ever")
        if low is not None and g["price"] <= low + 0.005:
            return (f"{g['id']}:atl:{g['price']}", f"ALL-TIME LOW · {g['name']}",
                    f"${g['price']:.2f} (−{g['cut_now']}%). The lowest price on record. {url}")
        return (f"{g['id']}:sale:{g['price']}", f"ON SALE · {g['name']}",
                f"${g['price']:.2f} (−{g['cut_now']}%). It has been ${low:.2f} before. {url}" if low else
                f"${g['price']:.2f} (−{g['cut_now']}%). {url}")
    if g["status"] == "forecast" and (g.get("p7") or 0) >= LIKELY_7D:
        rng = g.get("price_range") or [None, None]
        price = f" Likely ${rng[0]:.2f}–${rng[1]:.2f}." if rng[0] is not None else ""
        why = f" {g['next_event_name']} starts in {g['days_to_next_event']} days." if g.get("next_event_name") else ""
        return (f"{g['id']}:likely:{g.get('next_event', '')}", f"LIKELY SOON · {g['name']}",
                f"{round(g['p7'] * 100)}% chance of a sale within 7 days (now ${g['price']:.2f}).{price}{why} "
                f"Hold off buying. {url}")
    return None


def post(webhook: str, title: str, body: str) -> None:
    payload = json.dumps({"username": "Sale Waiting Game",
                          "embeds": [{"title": title, "description": body, "color": 0xD97735}]}).encode()
    req = urllib.request.Request(webhook, data=payload, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "steamwait-alerts"})
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def main(dry_run: bool) -> None:
    load_env()
    store = Store(data_dir=str(ROOT / "site" / "data"))
    ids = watchlist(store)
    if not ids:
        print(f"No games to watch. Add some to {WATCHLIST.name}.")
        return
    sent = set(json.loads(SENT.read_text())) if SENT.exists() else set()
    webhook = os.getenv("DISCORD_WEBHOOK_URL")
    if not webhook and not dry_run:
        print("DISCORD_WEBHOOK_URL isn't set in .env; printing instead of posting.")
        dry_run = True

    new = 0
    for appid in ids:
        g = store.game(appid)
        if not g:
            continue
        a = alert_for(g)
        if not a or a[0] in sent:
            continue
        key, title, body = a
        print(f"  {title}\n    {body}")
        if not dry_run:
            post(webhook, title, body)
            sent.add(key)
        new += 1
    if not dry_run:
        SENT.parent.mkdir(parents=True, exist_ok=True)
        SENT.write_text(json.dumps(sorted(sent)))
    print(f"Watching {len(ids)} games · {new} new alert(s){' (dry run)' if dry_run else ''}.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    main(p.parse_args().dry_run)
