# Sale Waiting Game API

Steam sale forecasts as JSON. Send a game and get back today's price, the chance it goes on sale within 7, 14 and 30 days, the likely sale price, its all-time low, and the next Steam seasonal sale.

- **Live docs:** https://steam-sale-api.onrender.com/docs
- **Website:** https://arya-sardesai.github.io/Steam-SaleWaitingGame/

Steam (PC) only. Prices are in CAD and updated daily, from the same forecasts as the website. **Forecasts are probabilities, not promises.**

## Example

```bash
curl -X POST https://steam-sale-api.onrender.com/forecast \
  -H "Content-Type: application/json" \
  -d '{"game": "Hades II", "platform": "PC"}'
```

```json
{
  "game": { "appid": 1145350, "name": "Hades II", "steam_url": "https://store.steampowered.com/app/1145350" },
  "as_of": "2026-12-09",
  "status": "forecast",
  "verdict": "wait",
  "price_now": 32.99,
  "chance_of_sale": { "within_7_days": 0.1, "within_14_days": 0.3, "within_30_days": 0.7 },
  "if_it_goes_on_sale": {
    "likely_discount_pct": 20,
    "discount_range_pct": [15, 25],
    "expected_price": { "low": 24.74, "high": 28.04 }
  },
  "next_steam_sale": { "name": "Steam Winter Sale 2026", "starts": "2026-12-17", "days_away": 8 },
  "all_time_low": { "price": 26.39, "deepest_discount_pct": 20 },
  "reasons": ["Steam Winter Sale 2026 starts in 8 days. Most games get discounted during these."],
  "matched_from": "Hades II",
  "other_matches": [{ "appid": 1145360, "name": "Hades", "status": "on_sale" }]
}
```

(The numbers above are illustrative.)

## Endpoints

| Method | Path | What it does |
|---|---|---|
| `POST` | `/forecast` | Forecast by game name. Body: `{"game": "...", "platform": "PC"}` |
| `GET` | `/games/{appid}` | Forecast by Steam app ID. Add `?history=true` for the full price history |
| `GET` | `/games/search?q=...` | Find games by name |
| `GET` | `/deals/{list}` | `likely_soon`, `biggest_savings`, `at_all_time_low`, `dont_buy_yet` |
| `GET` | `/model` | Model accuracy on the held-out year, vs a seasonal-sale baseline |
| `GET` | `/health` | Status, date of the data, and number of games |
| `POST` | `/alerts` | Email alert. Body: `{"email", "appid", "kind": "sale" \| "atl" \| "below", "target_price"}` |

What you get back:
- **Consoles:** a `platform` other than PC returns `422`.
- **Unknown games:** a game that isn't tracked returns `404` with a hint.
- **Never-discounted games:** they have `"status": "no_history"` and no `chance_of_sale`, since there's nothing to learn from yet.

## Email alerts

1. `POST /alerts` stores the request in Postgres. The first alert for an address sends a confirmation link (double opt-in), and nothing else is sent until it's clicked.
2. After each daily site update, a GitHub Action (`send_alerts.yml`) runs `python -m api.notify`. It checks every confirmed alert against the new prices and sends each person one email listing all their matches, through Brevo's API.
3. Each alert fires once per sale, then re-arms when the game goes back to full price. Every email has a one-click unsubscribe, for one alert or for all of them.

Only the email address and the alert are stored. The API is rate-limited, with up to 25 alerts per address.

Settings, as Render environment variables and GitHub secrets:

| Name | What |
|---|---|
| `DATABASE_URL` | Postgres connection string (e.g. Neon free tier) |
| `BREVO_API_KEY` | Brevo API key (free: 300 emails/day) |
| `ALERTS_FROM_EMAIL` | sender address verified in Brevo |

With none set, it uses a local SQLite file and prints emails instead of sending them, which is how local runs and the tests work.

## How it works

The API is read-only and has no database. It reads the JSON the website publishes on GitHub Pages and caches it for an hour, so it stays as fresh as the site, which updates daily. The forecasts themselves come from LightGBM models trained on 10 years of Steam price history: see the [main repo](https://github.com/Arya-Sardesai/Steam-SaleWaitingGame).

## Hosting

It runs on Render's free tier as a Docker web service, set up by `render.yaml` in the repo root. Render redeploys on every push that changes `api/`, but only after the **API tests** workflow passes. Free services sleep after 15 minutes without traffic, and the first request after that takes about a minute. The website starts waking it as soon as someone opens the alert form.

## Run locally

```bash
pip install -r api/requirements.txt
uvicorn api.app:app --reload            # reads the live site's data
SWG_DATA_DIR=site/data uvicorn api.app:app --reload   # or your local site/data
```

Then open http://127.0.0.1:8000/docs.
