# Power BI report: Steam pricing and sale forecasts

A Power BI layer on top of the same dbt warehouse that powers the website. It answers the business questions behind the project: how deep do discounts go, when do they happen, and how good are the forecasts?

```
Steam API + IsThereAnyDeal → Parquet → dbt + DuckDB (tested) → export_powerbi.py → Power BI
                                                             → predict.py → website
```

## 1. Refresh the data

```
python -m steamwait.export_powerbi
```

This writes a star schema to `data/powerbi/`. It also runs as part of `scripts/refresh_site.bat`.

| Table | Grain | Notes |
|---|---|---|
| `dim_game` | one row per game | price band, sale stats, Steam link and image URL |
| `dim_genre` | one row per genre | |
| `bridge_game_genre` | game × genre | games have several genres (many-to-many) |
| `dim_date` | one row per day, 2016 → today + 60 | Steam event names and flags |
| `fact_sale` | one row per sale | sales that started before tracking did are excluded |
| `fact_forecast` | one row per game, today | 7/14/30-day probabilities, discount and price ranges |
| `fact_forecast_log` | snapshot × game × horizon | weekly forecast snapshots, scored once their window closes |
| `fact_model_eval` | horizon × reliability bin | model card: AP vs seasonal rule, calibration bins |

## 2. Load it (Power Query)

1. **Home → Transform data → Manage Parameters → New.** Name it `DataFolder`, type Text, value `C:\Users\aryas\Desktop\Poject\Steam-SaleWaitingGame\data\powerbi\` (keep the trailing backslash).
2. For each table: **New Source → Blank Query → Advanced Editor**, then paste the following, changing the file name:
   ```
   let
       Source = Parquet.Document(File.Contents(DataFolder & "dim_game.parquet"))
   in
       Source
   ```
   Name each query after its file (`dim_game`, `fact_sale`, …). Skip `forecast_log_raw`, which is the exporter's working file.
3. Types to check:
   - date columns (`date`, `start_date`, `end_date`, `as_of`, `window_closes`) set to **Date**
   - money columns set to **Fixed decimal number**
4. **Close & Apply.**

## 3. Model view

Relationships (all one-to-many, single direction, unless noted):

| From (one) | To (many) | |
|---|---|---|
| `dim_game[game_key]` | `fact_sale[game_key]` | |
| `dim_game[game_key]` | `fact_forecast[game_key]` | |
| `dim_game[game_key]` | `fact_forecast_log[game_key]` | |
| `dim_genre[genre_key]` | `bridge_game_genre[genre_key]` | |
| `dim_game[game_key]` | `bridge_game_genre[game_key]` | **cross-filter: Both** (lets a genre slicer filter games) |
| `dim_date[date]` | `fact_sale[start_date]` | active |
| `dim_date[date]` | `fact_sale[end_date]` | **inactive**, used with `USERELATIONSHIP` |
| `dim_date[date]` | `fact_forecast_log[as_of]` | |

`fact_model_eval` stands alone.

Then:
- **Mark as date table:** select `dim_date`, Table tools → Mark as date table → `date`.
- **Sort by column:** `dim_date[month]` by `month_number`, `dim_date[weekday]` by `weekday_number`.
- **Data category:** `dim_game[image_url]` → **Image URL**, `dim_game[steam_url]` → **Web URL**.
- **Hide** the key columns in the fact tables, so people only see them on the dimensions.

## 4. Measures (DAX)

Put these in a `_Measures` table (Home → Enter data → empty table named `_Measures`).

```DAX
Games = DISTINCTCOUNT ( dim_game[game_key] )

Sales = COUNTROWS ( fact_sale )

Avg Cut % = AVERAGE ( fact_sale[cut_pct] ) / 100

Median Cut % = MEDIAN ( fact_sale[cut_pct] ) / 100

Avg Sale Length (days) = AVERAGE ( fact_sale[duration_days] )

Avg Days Between Sales = AVERAGE ( fact_sale[days_since_prev_sale] )

Sales in Steam Events % =
DIVIDE (
    CALCULATE ( [Sales], fact_sale[started_in_steam_event] = TRUE () ),
    [Sales]
)

Sales LY = CALCULATE ( [Sales], SAMEPERIODLASTYEAR ( dim_date[date] ) )

Sales YoY % = DIVIDE ( [Sales] - [Sales LY], [Sales LY] )

Sales Ending = CALCULATE ( [Sales], USERELATIONSHIP ( dim_date[date], fact_sale[end_date] ) )

Avg Saving ($) = AVERAGE ( fact_sale[saving] )

-- forecasts (today)
Likely On Sale (30d) = COUNTROWS ( FILTER ( fact_forecast, fact_forecast[p30] >= 0.6 ) )

Avg 30d Probability = AVERAGE ( fact_forecast[p30] )

Potential Saving ($) =
SUMX (
    FILTER ( fact_forecast, fact_forecast[verdict] = "wait" ),
    RELATED ( dim_game[current_price] ) - fact_forecast[price_high]
)

-- forecast accuracy (fills in as weekly snapshots mature)
Scored Forecasts = CALCULATE ( COUNTROWS ( fact_forecast_log ), fact_forecast_log[is_scored] = TRUE () )

Predicted Rate = CALCULATE ( AVERAGE ( fact_forecast_log[predicted_prob] ), fact_forecast_log[is_scored] = TRUE () )

Actual Rate =
DIVIDE (
    CALCULATE ( COUNTROWS ( fact_forecast_log ), fact_forecast_log[sale_happened] = TRUE () ),
    [Scored Forecasts]
)

Calibration Gap (pts) = ( [Predicted Rate] - [Actual Rate] ) * 100

-- model card
Model AP = MAX ( fact_model_eval[model_ap] )

Seasonal Rule AP = MAX ( fact_model_eval[seasonal_rule_ap] )

Lift vs Seasonal Rule % = DIVIDE ( [Model AP], [Seasonal Rule AP] ) - 1
```

Format the `%` measures as percentages and the `($)` ones as currency.

**Genre caution:** a game with three genres counts once in each genre's bar. That's correct per genre, but the bars don't add up to the total. Note it in a tooltip or subtitle.

## 5. Report pages

1. **Overview.** Cards: Games, Sales, Median Cut %, Sales in Steam Events %. A line chart of Sales by `year_month`. A "Next Steam sale" card filtered to the first future `steam_event`.
2. **Discounts.**
   - Median Cut % by genre (bar, sorted).
   - A matrix of Median Cut % with `price_band` on rows and `release_year` buckets on columns.
   - A histogram of `cut_pct`: group the column in bins of 10.
   - The top 15 publishers by Sales.
3. **Seasonality.**
   - A matrix heatmap of Sales with year on rows and month on columns, using conditional formatting with a background colour scale.
   - Sales by weekday.
   - A line chart of Sales by date, with `is_steam_event_day` as the legend.
4. **Wait or buy (today).**
   - A table: `image_url`, game, current price, p30, price_low–price_high, next_event.
   - Slicers for genre and price band.
   - A bar chart of game count by verdict.
   - Card: Potential Saving ($).
5. **Model performance.**
   - A clustered bar of Model AP vs Seasonal Rule AP by horizon.
   - A reliability scatter: `bin_predicted` on X, `bin_actual` on Y, size = `bin_n`, plus a y = x reference line from the Analytics pane.
   - Live accuracy: Predicted Rate vs Actual Rate by `as_of` week (it fills in as snapshots mature).

Style it to match the website, so it reads as one project:

| Role | Colour |
|---|---|
| Ink | `#1C1D1B` |
| Background | `#EDECE8` |
| Accent (wait / likely) | `#D97735` |
| Positive (buy / on sale) | `#66856B` |
| Neutral | `#A9A69D` |

Use square corners and no shadows.

## 6. Share it

- Save the report as `powerbi/steam_sales.pbix` and commit it.
- Export screenshots of each page to `powerbi/screenshots/`, and link them from the main README.
- **Publish to web** needs a Power BI Service account, which needs a work or school email (not Gmail). If you don't have one, the `.pbix` plus screenshots (or a short screen recording) is the standard way to show it.
