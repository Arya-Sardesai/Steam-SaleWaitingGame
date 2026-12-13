"""The emails and the small confirm/unsubscribe pages. Plain, on-brand, no tracking pixels."""
from __future__ import annotations

import html
import os

SITE_URL = os.getenv("SITE_URL", "https://arya-sardesai.github.io/Steam-SaleWaitingGame").rstrip("/")
API_URL = os.getenv("PUBLIC_API_URL", "https://steam-sale-api.onrender.com").rstrip("/")
ORANGE, INK, PAPER, GREEN, GREY = "#D97735", "#1C1D1B", "#EDECE8", "#66856B", "#55554F"

KIND_TEXT = {
    "sale": "goes on sale",
    "atl": "hits its all-time low",
    "below": "drops below {target}",
}


def condition(kind: str, target: float | None) -> str:
    return KIND_TEXT[kind].format(target=f"${target:.2f}" if target is not None else "")


def frequency_text(instant: bool, summary: str) -> str:
    parts = (["instant alerts"] if instant else []) + ([f"a {summary} summary"] if summary != "none" else [])
    return " and ".join(parts) if parts else "no emails"


def manage_url(person_token: str) -> str:
    return f"{API_URL}/alerts/manage?token={person_token}"


def unsub_all_url(person_token: str) -> str:
    return f"{API_URL}/alerts/unsubscribe-all?token={person_token}"


def _footer(person: dict | None, fallback_token: str | None = None) -> tuple[str, str]:
    """Manage + unsubscribe-all links for the bottom of every email."""
    if person:
        m, u = manage_url(person["token"]), unsub_all_url(person["token"])
    else:
        m, u = None, unsub_url(fallback_token, True)
    html_ = (f'<p style="color:{GREY};font-size:12px;margin-top:24px;border-top:1px solid #CFCDC6;padding-top:12px">'
             + (f'<a href="{m}" style="color:{GREY}">Manage alerts and how often we email</a> · ' if m else "")
             + f'<a href="{u}" style="color:{GREY}">Unsubscribe from everything</a></p>')
    text = (f"\nManage alerts and frequency: {m}" if m else "") + f"\nUnsubscribe from everything: {u}\n"
    return html_, text


def game_url(appid: int) -> str:
    return f"{SITE_URL}/#/game/{appid}"


def confirm_url(token: str) -> str:
    return f"{API_URL}/alerts/confirm?token={token}"


def unsub_url(token: str, everything: bool = False) -> str:
    return f"{API_URL}/alerts/unsubscribe?token={token}" + ("&all=1" if everything else "")


def _wrap(body: str) -> str:
    return f"""<!doctype html><html><body style="margin:0;background:{PAPER};font-family:Arial,Helvetica,sans-serif;color:{INK}">
<div style="background:{INK};padding:16px 24px"><span style="background:{ORANGE};color:{INK};font-weight:900;padding:2px 7px">%</span>
<span style="color:{PAPER};font-weight:800;letter-spacing:.02em;margin-left:8px;text-transform:uppercase">Sale Waiting Game</span></div>
<div style="max-width:560px;padding:28px 24px;font-size:15px;line-height:1.5">{body}</div></body></html>"""


def _button(href: str, label: str) -> str:
    return (f'<a href="{href}" style="display:inline-block;background:{ORANGE};color:{INK};font-weight:700;'
            f'text-decoration:none;padding:11px 18px;text-transform:uppercase;font-size:13px">{label}</a>')


# ---------------------------------------------------------------------------- confirmation
def confirmation(sub: dict, person: dict | None = None) -> tuple[str, str, str]:
    cond = condition(sub["kind"], sub.get("target_price"))
    name = html.escape(sub["game"])
    freq = frequency_text(person["instant"], person["summary"]) if person else "instant alerts"
    subject = f"Confirm your alert for {sub['game']}"
    body = f"""<p style="font-size:22px;font-weight:800;margin:0 0 12px">One click to confirm</p>
<p>You asked to be emailed when <b>{name}</b> {html.escape(cond)}. You chose <b>{freq}</b>.</p>
<p style="margin:22px 0">{_button(confirm_url(sub['token']), "Confirm alert")}</p>
<p style="color:{GREY};font-size:13px">Didn't ask for this? Ignore this email and nothing will be sent.
We only use your address for the alerts you set.</p>"""
    text = (f"You asked to be emailed when {sub['game']} {cond} ({freq}).\n\nConfirm: {confirm_url(sub['token'])}\n\n"
            "Didn't ask for this? Ignore this email and nothing will be sent.")
    return subject, _wrap(body), text


# ---------------------------------------------------------------------------- the alert itself
def alert_digest(items: list[dict], person: dict | None = None) -> tuple[str, str, str]:
    """items: [{sub, game (forecast record), headline}] for one email address."""
    first = items[0]
    subject = (f"{first['game']['name']}: {first['headline']}" if len(items) == 1
               else f"{len(items)} of your games have news")
    blocks, lines = [], []
    for it in items:
        g, sub = it["game"], it["sub"]
        low = g.get("lowest_ever")
        detail = f"${g['price']:.2f}" + (f" (−{g['cut_now']}%, was ${g['regular']:.2f})" if g.get("cut_now") else "")
        vs_low = ("The lowest price on record." if low is not None and g["price"] <= low + 0.005
                  else f"All-time low: ${low:.2f}." if low is not None else "")
        blocks.append(f"""<div style="border-top:3px solid {INK};padding:14px 0 18px">
<div style="font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:{GREEN};font-weight:700">{html.escape(it['headline'])}</div>
<div style="font-size:20px;font-weight:800;margin:4px 0">{html.escape(g['name'])}</div>
<div style="font-family:Consolas,monospace;font-size:16px">{detail}</div>
<div style="color:{GREY};font-size:13px;margin:4px 0 12px">{vs_low}</div>
{_button(f"https://store.steampowered.com/app/{g['id']}", "Open on Steam")}
&nbsp; <a href="{game_url(g['id'])}" style="color:{INK};font-size:13px">See the price history</a>
<div style="color:{GREY};font-size:12px;margin-top:10px">You get this because you asked for an email when it {html.escape(condition(sub['kind'], sub.get('target_price')))}.
<a href="{unsub_url(sub['token'])}" style="color:{GREY}">Stop this alert</a></div></div>""")
        lines.append(f"{it['headline']}: {g['name']} is {detail}. {vs_low}\nSteam: https://store.steampowered.com/app/{g['id']}\n"
                     f"Stop this alert: {unsub_url(sub['token'])}\n")
    f_html, f_text = _footer(person, items[0]["sub"]["token"])
    note = f'<p style="color:{GREY};font-size:12px;margin-top:20px">Sale end dates are set by the publisher, so don\'t wait too long.</p>'
    return subject, _wrap("".join(blocks) + note + f_html), "\n".join(lines) + f_text


# ---------------------------------------------------------------------------- weekly / monthly summary
def summary_email(person: dict, rows: list[dict], as_of: str, next_sale: dict | None) -> tuple[str, str, str]:
    """rows: [{sub, game (forecast record or None)}], one per alert. Sorted: on sale first."""
    period = "week" if person["summary"] == "weekly" else "month"
    games = {}
    for r in rows:                                  # one row per game even with several alerts on it
        if r["game"]:
            games.setdefault(r["game"]["id"], r)
    items = sorted(games.values(), key=lambda r: (r["game"]["status"] != "on_sale", -(r["game"].get("p30") or 0)))
    on_sale = sum(r["game"]["status"] == "on_sale" for r in items)
    subject = (f"Your {period} in Steam prices: {on_sale} of {len(items)} on sale" if on_sale
               else f"Your {period} in Steam prices: nothing on sale yet")
    cells, lines = [], []
    for r in items:
        g = r["game"]
        low = g.get("lowest_ever")
        if g["status"] == "on_sale":
            at_low = low is not None and g["price"] <= low + 0.005
            state = f'<b style="color:{GREEN}">−{g.get("cut_now", 0)}%{" · all-time low" if at_low else ""}</b>'
            t_state = f"on sale −{g.get('cut_now', 0)}%" + (" (all-time low)" if at_low else "")
        elif g.get("p30") is not None:
            state = f'full price · <span style="color:{ORANGE}">{round(g["p30"] * 100)}% chance of a sale in 30 days</span>'
            t_state = f"full price, {round(g['p30'] * 100)}% chance of a sale in 30 days"
        elif low is None:
            state, t_state = "full price · never discounted", "full price, never discounted"
        else:
            state, t_state = "full price", "full price"
        cells.append(f"""<tr><td style="padding:10px 0;border-bottom:1px solid #CFCDC6">
<a href="{game_url(g['id'])}" style="color:{INK};font-weight:700;text-decoration:none">{html.escape(g['name'])}</a><br>
<span style="font-size:13px;color:{GREY}">{state}{f" · low ${low:.2f}" if low is not None else ""}</span></td>
<td style="padding:10px 0;border-bottom:1px solid #CFCDC6;text-align:right;font-family:Consolas,monospace;font-size:15px;white-space:nowrap">${g['price']:.2f}</td></tr>""")
        lines.append(f"- {g['name']}: ${g['price']:.2f}, {t_state}" + (f", all-time low ${low:.2f}" if low is not None else ""))
    upcoming = (f'<p style="background:{INK};color:{PAPER};padding:10px 14px;font-size:14px">Next Steam sale: '
                f'<b style="color:{ORANGE}">{html.escape(next_sale["name"])}</b>, starts {next_sale["date"]}</p>' if next_sale else "")
    body = (f'<p style="font-size:22px;font-weight:800;margin:0 0 4px">Your {period} in Steam prices</p>'
            f'<p style="color:{GREY};font-size:13px;margin:0 0 16px">Prices as of {as_of}, in CAD.</p>{upcoming}'
            f'<table style="width:100%;border-collapse:collapse;border-top:3px solid {INK}">{"".join(cells)}</table>')
    f_html, f_text = _footer(person)
    text = f"Your {period} in Steam prices (as of {as_of})\n\n" + "\n".join(lines) + "\n" + (
        f"\nNext Steam sale: {next_sale['name']}, starts {next_sale['date']}\n" if next_sale else "") + f_text
    return subject, _wrap(body + f_html), text


def manage_page(person: dict, subs: list[dict], saved: bool = False) -> str:
    chk = "checked" if person["instant"] else ""
    radio = "".join(
        f'<label style="display:block;margin:6px 0"><input type="radio" name="summary" value="{v}" '
        f'{"checked" if person["summary"] == v else ""}> {label}</label>'
        for v, label in (("none", "No summary"), ("weekly", "Weekly summary of all my games"),
                         ("monthly", "Monthly summary of all my games")))
    rows = "".join(
        f'<tr><td style="padding:8px 0;border-bottom:1px solid #CFCDC6"><a href="{game_url(s["appid"])}" style="color:{INK}">'
        f'{html.escape(s["game"])}</a><br><span style="font-size:13px;color:{GREY}">when it {html.escape(condition(s["kind"], s["target_price"]))}'
        f'{"" if s["confirmed"] else " · waiting for confirmation"}</span></td>'
        f'<td style="text-align:right;border-bottom:1px solid #CFCDC6"><a href="{unsub_url(s["token"])}" style="color:{GREY};font-size:13px">Remove</a></td></tr>'
        for s in subs) or f'<tr><td style="color:{GREY};padding:8px 0">No alerts yet. Set one from any game page.</td></tr>'
    form = f"""<form method="post" action="{API_URL}/alerts/manage" style="margin:0 0 28px">
<input type="hidden" name="token" value="{person['token']}">
<label style="display:block;margin:6px 0"><input type="checkbox" name="instant" value="true" {chk}>
 <b>Instant alerts</b>: email me as soon as a game meets its condition</label>
<div style="margin-top:12px">{radio}</div>
<p style="margin-top:16px">{'<span style="color:%s;font-weight:700">Saved.</span> ' % GREEN if saved else ''}
<button type="submit" style="background:{ORANGE};border:0;color:{INK};font-weight:700;padding:10px 16px;text-transform:uppercase;cursor:pointer">Save</button></p></form>"""
    body = (f"<p style=\"font-size:15px\">Settings for <b>{html.escape(person['email'])}</b>.</p>{form}"
            f'<h2 style="font-size:20px;text-transform:uppercase;border-top:3px solid {INK};padding-top:10px">Your alerts</h2>'
            f'<table style="width:100%;border-collapse:collapse">{rows}</table>'
            f'<p style="margin-top:28px;font-size:13px"><a href="{unsub_all_url(person["token"])}" style="color:{GREY}">Unsubscribe from everything</a></p>')
    return page("Email settings", body, link_label="Back to the site")


# ---------------------------------------------------------------------------- landing pages
def page(title: str, message: str, link: str | None = None, link_label: str = "Back to Sale Waiting Game") -> str:
    link = link or SITE_URL + "/"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · Sale Waiting Game</title></head>
<body style="margin:0;background:{PAPER};font-family:Arial,Helvetica,sans-serif;color:{INK}">
<div style="background:{INK};padding:18px 28px"><span style="background:{ORANGE};color:{INK};font-weight:900;padding:2px 7px">%</span>
<span style="color:{PAPER};font-weight:800;margin-left:8px;text-transform:uppercase">Sale Waiting Game</span></div>
<div style="max-width:560px;padding:48px 28px"><h1 style="font-size:40px;line-height:1;margin:0 0 16px;text-transform:uppercase">{html.escape(title)}</h1>
<div style="font-size:17px">{message}</div><p style="margin-top:28px">{_button(link, link_label)}</p></div></body></html>"""
