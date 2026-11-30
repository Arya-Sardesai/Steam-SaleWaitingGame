"""Export a Power BI-ready star schema from the dbt warehouse.

    python -m steamwait.export_powerbi

Writes Parquet files to data/powerbi/ (Power BI: Get Data -> Parquet, or Folder):

  Dimensions
    dim_game            one row per modelable game (current price, sale stats, price band)
    dim_genre           one row per genre
    bridge_game_genre   game <-> genre (a game has several genres: many-to-many)
    dim_date            calendar 2016 -> today+60, with Steam event flags

  Facts
    fact_sale           one row per sale (excludes sales that started before tracking did)
    fact_forecast       today's forecast per game (read from site/data, written by predict.py)
    fact_forecast_log   every day's forecasts, appended each run, scored once the window has passed
    fact_model_eval     model card: AP vs seasonal rule per horizon + reliability bins

Runs on Windows or WSL. Read-only on the warehouse.
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
WAREHOUSE = ROOT / "data" / "warehouse.duckdb"
SITE_DATA = ROOT / "site" / "data"
OUT = ROOT / "data" / "powerbi"
HORIZONS = (7, 14, 30)
warnings.filterwarnings("ignore", message=".*generic.*unit.*")  # pandas-internal NumPy notice, harmless


def q(con, sql: str) -> pd.DataFrame:
    return con.sql(sql).df()


def save(df: pd.DataFrame, name: str) -> None:
    df.to_parquet(OUT / f"{name}.parquet", index=False)
    print(f"  {name:<20} {len(df):>10,} rows")


def build_dims(con) -> tuple[pd.DataFrame, pd.Timestamp]:
    as_of = pd.Timestamp(str(con.sql("select max(price_as_of) from dim_games").fetchall()[0][0]))

    dim_game = q(con, """
        select appid                                   as game_key,
               name                                    as game,
               coalesce(main_publisher, 'Unknown')     as publisher,
               release_date,
               year(release_date)                      as release_year,
               try_cast(metacritic as integer)         as metacritic,
               current_regular_cents / 100.0           as regular_price,
               current_price_cents / 100.0             as current_price,
               current_cut_percent                     as current_cut_pct,
               is_on_sale_now,
               total_sales                             as sales_recorded,
               deepest_cut_ever                        as deepest_cut_pct,
               lowest_price_ever_cents / 100.0         as lowest_price_ever,
               round(typical_cut_percent, 0)           as typical_cut_pct,
               round(typical_days_between_sales, 0)    as typical_days_between_sales,
               case when current_regular_cents is null then 'Unknown'
                    when current_regular_cents < 1000 then '1. Under $10'
                    when current_regular_cents < 2000 then '2. $10–20'
                    when current_regular_cents < 4000 then '3. $20–40'
                    when current_regular_cents < 6000 then '4. $40–60'
                    else '5. $60+' end                 as price_band,
               'https://store.steampowered.com/app/' || appid as steam_url,
               'https://shared.cloudflare.steamstatic.com/store_item_assets/steam/apps/'
                   || appid || '/header.jpg'           as image_url
        from dim_games
        where is_modelable
    """)

    genres = q(con, """
        select distinct appid as game_key, trim(g) as genre
        from (select appid, unnest(genres) as g from dim_games where is_modelable)
        where g is not null and trim(g) <> ''
    """)
    dim_genre = (genres[["genre"]].drop_duplicates().sort_values("genre").reset_index(drop=True))
    dim_genre.insert(0, "genre_key", range(1, len(dim_genre) + 1))
    bridge = genres.merge(dim_genre, on="genre")[["game_key", "genre_key"]]

    # calendar with Steam event flags (the seeded calendar + detected platform-wide sale spikes)
    end = (as_of + pd.Timedelta(days=60)).strftime("%Y-%m-%d")
    days = pd.DataFrame({"date": pd.date_range("2016-01-01", end, freq="D")})
    seeded = q(con, "select event_name, start_date, end_date from steam_events")
    seed_rows = [(d, r.event_name) for r in seeded.itertuples()
                 for d in pd.date_range(r.start_date, r.end_date, freq="D")]
    detected = q(con, "select start_date as date, known_event from fct_platform_sale_days where is_major_event")
    events = pd.concat([pd.DataFrame(seed_rows, columns=["date", "steam_event"]),
                        detected.rename(columns={"known_event": "steam_event"})
                                .assign(steam_event=lambda d: d["steam_event"].fillna("Steam sale"))])
    events["date"] = pd.to_datetime(events["date"])
    events = events.drop_duplicates("date")
    dim_date = days.merge(events, on="date", how="left")
    dim_date["year"] = dim_date["date"].dt.year
    dim_date["quarter"] = dim_date["date"].dt.quarter
    dim_date["month_number"] = dim_date["date"].dt.month
    dim_date["month"] = dim_date["date"].dt.strftime("%b")
    dim_date["year_month"] = dim_date["date"].dt.strftime("%Y-%m")
    dim_date["weekday_number"] = dim_date["date"].dt.isocalendar().day.astype(int)
    dim_date["weekday"] = dim_date["date"].dt.strftime("%a")
    dim_date["is_steam_event_day"] = dim_date["steam_event"].notna()
    dim_date["is_past"] = dim_date["date"] <= as_of
    dim_date["date"] = dim_date["date"].dt.date

    save(dim_game, "dim_game")
    save(dim_genre, "dim_genre")
    save(bridge, "bridge_game_genre")
    save(dim_date, "dim_date")
    return dim_game, as_of


def build_sales(con) -> None:
    fact_sale = q(con, """
        select s.sale_id,
               s.appid                         as game_key,
               s.sale_number,
               s.start_date,
               s.end_date,
               s.is_ongoing,
               s.duration_days,
               s.max_cut_percent               as cut_pct,
               s.regular_cents / 100.0         as regular_price,
               s.min_price_cents / 100.0       as sale_price,
               s.max_saving_cents / 100.0      as saving,
               s.days_since_prev_sale,
               coalesce(p.is_major_event, false) as started_in_steam_event
        from fct_sale_events s
        join dim_games g on g.appid = s.appid and g.is_modelable
        left join fct_platform_sale_days p on p.start_date = s.start_date
        where not s.is_left_censored
    """)
    save(fact_sale, "fact_sale")


def read_forecasts(dim_game: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for shard in sorted((SITE_DATA / "games").glob("*.json")):
        for g in json.loads(shard.read_text(encoding="utf-8")).values():
            rows.append({
                "game_key": g["id"], "status": g["status"], "verdict": g.get("verdict"),
                "p7": g.get("p7"), "p14": g.get("p14"), "p30": g.get("p30"),
                "cut_likely_pct": g.get("cut_likely"),
                "cut_low_pct": (g.get("cut_range") or [None, None])[0],
                "cut_high_pct": (g.get("cut_range") or [None, None])[1],
                "price_low": (g.get("price_range") or [None, None])[0],
                "price_high": (g.get("price_range") or [None, None])[1],
                "next_event": g.get("next_event_name"), "days_to_next_event": g.get("days_to_next_event"),
            })
    f = pd.DataFrame(rows)
    return f[f["game_key"].isin(dim_game["game_key"])]


def build_forecasts(con, dim_game: pd.DataFrame, as_of: pd.Timestamp) -> None:
    if not (SITE_DATA / "index.json").exists():
        print("  (no site/data yet: run python -m steamwait.predict first; skipping forecast tables)")
        return
    f = read_forecasts(dim_game)
    f.insert(0, "as_of", as_of.normalize())
    save(f, "fact_forecast")

    # Append today's forecasts to a running log, then score every forecast whose window has closed.
    # Kept weekly (Mondays) plus the latest day, so a year is ~52 snapshots instead of 365.
    log_path = OUT / "forecast_log_raw.parquet"
    today = f.loc[f["status"] == "forecast", ["as_of", "game_key", "p7", "p14", "p30"]]
    if log_path.exists():
        old = pd.read_parquet(log_path)
        old = old[(old["as_of"] != as_of.normalize()) & (old["as_of"].dt.dayofweek == 0)]
        log = pd.concat([old, today], ignore_index=True) if len(old) else today
    else:
        log = today
    log.to_parquet(log_path, index=False)

    con.register("log_df", log)
    scored = q(con, f"""
        with starts as (
            select appid, start_date from fct_sale_events where not is_left_censored
        )
        select l.as_of, l.game_key, h.horizon,
               case h.horizon when 7 then l.p7 when 14 then l.p14 else l.p30 end as predicted_prob,
               l.as_of + h.horizon * interval 1 day                               as window_closes,
               l.as_of + h.horizon * interval 1 day <= date '{as_of.date()}'      as is_scored,
               case when l.as_of + h.horizon * interval 1 day <= date '{as_of.date()}'
                    then exists (select 1 from starts s
                                 where s.appid = l.game_key
                                   and s.start_date >  l.as_of::date
                                   and s.start_date <= (l.as_of + h.horizon * interval 1 day)::date)
               end                                                                  as sale_happened
        from log_df l
        cross join (select unnest([{', '.join(map(str, HORIZONS))}]) as horizon) h
    """)
    save(scored, "fact_forecast_log")


def build_model_eval() -> None:
    path = SITE_DATA / "model_card.json"
    if not path.exists():
        return
    card = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for h in HORIZONS:
        m = card.get(f"timing_{h}d")
        if not m:
            continue
        for r in m.get("reliability", []):
            rows.append({"horizon": h, "model_ap": m["average_precision"],
                         "seasonal_rule_ap": m["seasonal_rule_average_precision"],
                         "roc_auc": m["roc_auc"], "base_rate": m["positive_rate"],
                         "bin_predicted": r["predicted"], "bin_actual": r["actual"], "bin_n": r["n"]})
    save(pd.DataFrame(rows), "fact_model_eval")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(WAREHOUSE), read_only=True)
    print(f"Exporting Power BI tables -> {OUT}")
    dim_game, as_of = build_dims(con)
    build_sales(con)
    build_forecasts(con, dim_game, as_of)
    build_model_eval()
    print(f"Done (data as of {as_of.date()}).")


if __name__ == "__main__":
    main()
