---
title: Sale Waiting Game API
emoji: 🎮
colorFrom: gray
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
short_description: Steam sale forecasts as JSON. Buy now or wait?
---

# Sale Waiting Game API

Steam sale forecasts as JSON. Send a game and get back today's price, the chance it goes on sale within 7, 14 and 30 days, the likely sale price, its all-time low, and the next Steam seasonal sale.

- **Live docs:** https://arya2305-steam-sale-api.hf.space/docs
- **Website:** https://arya-sardesai.github.io/Steam-SaleWaitingGame/

Steam (PC) only. Prices are in CAD and updated daily, from the same forecasts as the website. **Forecasts are probabilities, not promises.**

## Example

```bash
curl -X POST https://arya2305-steam-sale-api.hf.space/forecast \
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

What you get back:
- **Consoles:** a `platform` other than PC returns `422`.
- **Unknown games:** a game that isn't tracked returns `404` with a hint.
- **Never-discounted games:** they have `"status": "no_history"` and no `chance_of_sale`, since there's nothing to learn from yet.

## How it works

The API is read-only and has no database. It reads the JSON the website publishes on GitHub Pages and caches it for an hour, so it stays as fresh as the site, which updates daily. The forecasts themselves come from LightGBM models trained on 10 years of Steam price history: see the [main repo](https://github.com/Arya-Sardesai/Steam-SaleWaitingGame).

## Run locally

```bash
pip install -r api/requirements.txt
uvicorn api.app:app --reload            # reads the live site's data
SWG_DATA_DIR=site/data uvicorn api.app:app --reload   # or your local site/data
```

Then open http://127.0.0.1:8000/docs.
