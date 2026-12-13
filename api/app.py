"""Sale Waiting Game API: Steam sale forecasts as JSON.

    uvicorn api.app:app --reload        # from the repo root, then open http://127.0.0.1:8000/docs

Everything here is read-only and comes from the same daily forecasts as the website.
Forecasts are probabilities, never promises: no endpoint claims a sale *will* happen.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator

try:                       # works both as `api.app` (repo) and `app` (inside the Docker image)
    from .store import Store
    from .alerts import router as alerts_router
    from .db import get_db
except ImportError:
    from store import Store
    from alerts import router as alerts_router
    from db import get_db

store = Store.from_env()

app = FastAPI(
    title="Sale Waiting Game API",
    version="1.0.0",
    description=(
        "Should you buy a Steam game now or wait for a sale? Forecasts for every tracked Steam game: "
        "the chance it goes on sale within 7, 14 and 30 days, the likely discount and price, "
        "and the next Steam seasonal sale.\n\n"
        "**Steam (PC) only.** Prices in CAD. Updated daily. Forecasts are probabilities, not promises.\n\n"
        "**Email alerts:** `POST /alerts` with an email and a Steam app id. The first alert for an address "
        "sends a confirmation link; every alert email has a one-click unsubscribe.\n\n"
        "Website: https://arya-sardesai.github.io/Steam-SaleWaitingGame/"
    ),
)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"])
app.include_router(alerts_router)

PC_PLATFORMS = {"pc", "steam", "windows", "win", "mac", "macos", "linux", "steam deck", "steamdeck"}
NOTE = ("Probabilities, not promises: a 70% chance means about 7 in 10 similar situations ended in a sale. "
        "Publishers decide discounts.")


# ---------------------------------------------------------------------------- request / response models
class ForecastRequest(BaseModel):
    game: str = Field(..., min_length=1, max_length=200, examples=["Hades"])
    platform: str = Field("PC", examples=["PC"], description="Only Steam (PC) is covered.")

    @field_validator("platform")
    @classmethod
    def pc_only(cls, v: str) -> str:
        if v.strip().lower() not in PC_PLATFORMS:
            raise ValueError(f"'{v}' isn't covered. This API only tracks Steam (PC) prices.")
        return "PC"


class SaleChance(BaseModel):
    within_7_days: float
    within_14_days: float
    within_30_days: float


class ExpectedPrice(BaseModel):
    low: float
    high: float


class IfOnSale(BaseModel):
    likely_discount_pct: int
    discount_range_pct: list[int] = Field(description="80% of similar sales landed in this range")
    expected_price: ExpectedPrice


class NextSteamSale(BaseModel):
    name: str
    starts: date
    days_away: int


class AllTimeLow(BaseModel):
    price: float
    deepest_discount_pct: int


class Game(BaseModel):
    appid: int
    name: str
    publisher: str | None = None
    genres: list[str] = []
    steam_url: str
    image_url: str


class PricePoint(BaseModel):
    date: date
    price: float
    discount_pct: int


class Forecast(BaseModel):
    game: Game
    as_of: date
    status: Literal["forecast", "on_sale", "no_history"]
    verdict: Literal["wait", "buy", "toss_up", "on_sale"] | None
    price_now: float | None
    regular_price: float | None
    discount_now_pct: int
    chance_of_sale: SaleChance | None = None
    if_it_goes_on_sale: IfOnSale | None = None
    next_steam_sale: NextSteamSale | None = None
    all_time_low: AllTimeLow | None = None
    times_on_sale: int = 0
    reasons: list[str] = []
    note: str = NOTE
    history: list[PricePoint] | None = None


class Match(BaseModel):
    appid: int
    name: str
    status: str


class ForecastResponse(Forecast):
    matched_from: str = Field(description="What you searched for")
    other_matches: list[Match] = []


# ---------------------------------------------------------------------------- helpers
def to_forecast(g: dict, with_history: bool = False) -> dict:
    idx = store.index()
    on_sale = g["status"] == "on_sale"
    out = {
        "game": {
            "appid": g["id"], "name": g["name"], "publisher": g.get("publisher"), "genres": g.get("genres") or [],
            "steam_url": f"https://store.steampowered.com/app/{g['id']}",
            "image_url": f"https://shared.cloudflare.steamstatic.com/store_item_assets/steam/apps/{g['id']}/header.jpg",
        },
        "as_of": idx["as_of"],
        "status": g["status"],
        "verdict": g.get("verdict"),
        "price_now": g.get("price"),
        "regular_price": g.get("regular"),
        "discount_now_pct": g.get("cut_now", 0) if on_sale else 0,
        "times_on_sale": g.get("sales_recorded") or 0,
        "reasons": [r["text"] for r in g.get("reasons") or []],
    }
    if g.get("p30") is not None:
        out["chance_of_sale"] = {"within_7_days": g["p7"], "within_14_days": g["p14"], "within_30_days": g["p30"]}
    if g.get("cut_range") and g.get("price_range"):
        out["if_it_goes_on_sale"] = {
            "likely_discount_pct": g["cut_likely"], "discount_range_pct": g["cut_range"],
            "expected_price": {"low": g["price_range"][0], "high": g["price_range"][1]},
        }
    if g.get("lowest_ever") is not None:
        out["all_time_low"] = {"price": g["lowest_ever"], "deepest_discount_pct": g.get("deepest_ever") or 0}
    nxt = next_steam_sale(idx)
    if nxt:
        out["next_steam_sale"] = nxt
    if with_history:
        epoch = date.fromisoformat(idx["history_epoch"])
        out["history"] = [{"date": epoch + timedelta(days=d), "price": c / 100, "discount_pct": cut}
                          for d, c, cut in g.get("history") or []]
    return out


def next_steam_sale(idx: dict) -> dict | None:
    today = date.fromisoformat(idx["as_of"])     # same day the forecast and its reasons were made
    for e in idx.get("events", []):
        start = date.fromisoformat(e["date"])
        if start >= today and "sale" in e["name"].lower():
            return {"name": e["name"], "starts": start, "days_away": (start - today).days}
    return None


def not_found(query: str) -> HTTPException:
    return HTTPException(404, {
        "error": f"No tracked Steam game matches '{query}'.",
        "hint": "Adult-only games, free games and games without a Canadian store price aren't tracked. "
                "Try GET /games/search?q=... to look up the exact name.",
    })


# ---------------------------------------------------------------------------- endpoints
@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/docs")


@app.get("/health", tags=["meta"])
def health():
    idx = store.index()
    try:
        alerts = get_db().kind
    except Exception:  # noqa: BLE001
        alerts = "unavailable"
    return {"status": "ok", "data_as_of": idx["as_of"], "games": len(idx["games"]), "alerts_storage": alerts}


@app.post("/forecast", response_model=ForecastResponse, tags=["forecasts"],
          summary="Forecast for a game, by name")
def forecast(req: ForecastRequest, history: bool = Query(False, description="Include the full price history")):
    """Send a game name and get back: today's price, the chance of a sale within 7/14/30 days,
    the likely sale price, the all-time low, and the next Steam seasonal sale."""
    matches = store.search(req.game, limit=6)
    if not matches:
        raise not_found(req.game)
    g = store.game(matches[0]["appid"])
    if g is None:
        raise not_found(req.game)
    return {**to_forecast(g, history), "matched_from": req.game, "other_matches": matches[1:]}


@app.get("/games/search", response_model=list[Match], tags=["games"], summary="Find games by name")
def search(q: str = Query(..., min_length=2, max_length=200, examples=["hades"]),
           limit: int = Query(10, ge=1, le=50)):
    return store.search(q, limit)


@app.get("/games/{appid}", response_model=Forecast, tags=["forecasts"], summary="Forecast for a game, by Steam app id")
def game(appid: int, history: bool = Query(False, description="Include the full price history")):
    g = store.game(appid)
    if g is None:
        raise not_found(str(appid))
    return to_forecast(g, history)


@app.get("/deals/{list_name}", tags=["deals"], summary="Today's shortlists")
def deals(list_name: Literal["likely_soon", "biggest_savings", "at_all_time_low", "dont_buy_yet"],
          limit: int = Query(20, ge=1, le=100)):
    """
    - **likely_soon**: full price now, high chance of a sale within 30 days
    - **biggest_savings**: where waiting saves the most money
    - **at_all_time_low**: on sale right now at the lowest price on record
    - **dont_buy_yet**: full price now, but usually discounted deeply and often
    """
    b = store.browse()
    return {"as_of": b["as_of"], "list": list_name, "games": b[list_name][:limit]}


@app.get("/model", tags=["meta"], summary="How accurate the forecasts are")
def model():
    card = store.model_card()
    out = {"as_of": card.get("as_of"), "timing": {}, "discount": card.get("discount")}
    for h in (7, 14, 30):
        m = card.get(f"timing_{h}d")
        if m:
            out["timing"][f"{h}_days"] = {
                "test_period": m["test_period"],
                "average_precision": m["average_precision"],
                "seasonal_rule_average_precision": m["seasonal_rule_average_precision"],
                "roc_auc": m["roc_auc"],
            }
    return out
