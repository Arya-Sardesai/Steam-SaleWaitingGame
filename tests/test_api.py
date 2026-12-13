"""API tests against a tiny fake data folder (no network)."""
import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    soon = (date.today() + timedelta(days=8)).isoformat()
    (tmp_path / "games").mkdir()
    index = {
        "as_of": date.today().isoformat(), "shards": 64, "history_epoch": "2016-01-01",
        "events": [{"date": soon, "name": "Steam Winter Sale"}],
        "games": [[1145360, "Hades", "s"], [1145350, "Hades II", "f"], [10, "Counter-Strike", "n"]],
    }
    hades2 = {"id": 1145350, "name": "Hades II", "publisher": "Supergiant Games", "genres": ["Action"],
              "price": 32.99, "regular": 32.99, "lowest_ever": 26.39, "deepest_ever": 20, "sales_recorded": 2,
              "history": [[3000, 3299, 0], [3200, 2639, 20]], "status": "forecast", "verdict": "wait",
              "p7": 0.1, "p14": 0.3, "p30": 0.7, "cut_likely": 20, "cut_range": [15, 25],
              "price_range": [24.74, 28.04], "reasons": [{"text": "Steam Winter Sale starts in 8 days.", "dir": "+"}]}
    hades = {"id": 1145360, "name": "Hades", "price": 8.12, "regular": 32.49, "lowest_ever": 8.12,
             "deepest_ever": 75, "sales_recorded": 30, "history": [], "status": "on_sale", "verdict": "on_sale",
             "cut_now": 75, "reasons": []}
    cs = {"id": 10, "name": "Counter-Strike", "price": 11.49, "regular": 11.49, "history": [],
          "status": "no_history", "verdict": None, "sales_recorded": 0}
    shards = {}
    for g in (hades2, hades, cs):
        shards.setdefault(g["id"] % 64, {})[str(g["id"])] = g
    for n, games in shards.items():
        (tmp_path / "games" / f"{n:02d}.json").write_text(json.dumps(games))
    (tmp_path / "index.json").write_text(json.dumps(index))
    (tmp_path / "browse.json").write_text(json.dumps({"as_of": index["as_of"], "likely_soon": [hades2],
                                                      "biggest_savings": [], "at_all_time_low": [hades],
                                                      "dont_buy_yet": []}))
    (tmp_path / "model_card.json").write_text(json.dumps({"as_of": index["as_of"], "timing_30d": {
        "test_period": "2025-11 to 2026-11", "average_precision": 0.86,
        "seasonal_rule_average_precision": 0.62, "roc_auc": 0.9}}))

    import api.app as appmod
    from api.store import Store
    monkeypatch.setattr(appmod, "store", Store(data_dir=str(tmp_path)))
    return TestClient(appmod.app)


def test_forecast_by_name_exact_match_wins(client):
    r = client.post("/forecast", json={"game": "hades", "platform": "PC"})
    assert r.status_code == 200
    body = r.json()
    assert body["game"]["name"] == "Hades"
    assert body["status"] == "on_sale" and body["discount_now_pct"] == 75
    assert body["all_time_low"]["price"] == 8.12
    assert [m["name"] for m in body["other_matches"]] == ["Hades II"]


def test_forecast_fields(client):
    body = client.post("/forecast", json={"game": "Hades II"}).json()
    assert body["chance_of_sale"] == {"within_7_days": 0.1, "within_14_days": 0.3, "within_30_days": 0.7}
    assert body["if_it_goes_on_sale"]["expected_price"] == {"low": 24.74, "high": 28.04}
    assert body["next_steam_sale"]["days_away"] == 8
    assert body["reasons"] == ["Steam Winter Sale starts in 8 days."]
    assert body["history"] is None


def test_history_is_dated(client):
    body = client.get("/games/1145350", params={"history": True}).json()
    assert body["history"][0] == {"date": (date(2016, 1, 1) + timedelta(days=3000)).isoformat(),
                                  "price": 32.99, "discount_pct": 0}


def test_console_platforms_are_rejected(client):
    r = client.post("/forecast", json={"game": "Hades", "platform": "PS5"})
    assert r.status_code == 422
    assert "Steam (PC)" in r.text


def test_unknown_game_404(client):
    r = client.post("/forecast", json={"game": "GTA 6"})
    assert r.status_code == 404
    assert "No tracked Steam game" in r.text


def test_no_history_game_has_no_forecast(client):
    body = client.get("/games/10").json()
    assert body["status"] == "no_history" and body["chance_of_sale"] is None


def test_search_and_deals_and_model(client):
    assert [g["name"] for g in client.get("/games/search", params={"q": "had"}).json()] == ["Hades", "Hades II"]
    assert client.get("/deals/at_all_time_low").json()["games"][0]["name"] == "Hades"
    assert client.get("/deals/nonsense").status_code == 422
    assert client.get("/model").json()["timing"]["30_days"]["average_precision"] == 0.86
    assert client.get("/health").json()["games"] == 3
