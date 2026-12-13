"""Where the API gets its data: the same JSON files the website reads.

By default it reads the live site on GitHub Pages, so the API is always as fresh
as the site (the daily refresh updates both). For local runs and tests, point
SWG_DATA_DIR at a folder instead (e.g. site/data).

    SWG_DATA_URL   base URL of the site's data folder (default: the live site)
    SWG_DATA_DIR   local folder with index.json, browse.json, games/NN.json (overrides the URL)
    SWG_CACHE_TTL  seconds to keep files before re-fetching (default 3600)
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from pathlib import Path

DEFAULT_URL = "https://arya-sardesai.github.io/Steam-SaleWaitingGame/data"


def normalise(name: str) -> str:
    """'DOOM Eternal™' -> 'doom eternal'. Used for matching names people type."""
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z0-9]+", " ", name.lower())
    return re.sub(r"\s+", " ", name).strip()


class Store:
    def __init__(self, data_dir: str | None = None, data_url: str | None = None, ttl: int | None = None):
        self.data_dir = Path(data_dir) if data_dir else None
        self.data_url = (data_url or DEFAULT_URL).rstrip("/")
        self.ttl = ttl if ttl is not None else int(os.getenv("SWG_CACHE_TTL", "3600"))
        self._cache: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()
        if self.data_dir:
            self._client = None
        else:
            import httpx   # only needed when reading the live site
            self._client = httpx.Client(timeout=20, follow_redirects=True)
        self._names: tuple[str, list] | None = None   # (as_of, [(normalised, id, name, flag)])

    @classmethod
    def from_env(cls) -> "Store":
        return cls(data_dir=os.getenv("SWG_DATA_DIR"), data_url=os.getenv("SWG_DATA_URL"))

    # ------------------------------------------------------------------ raw files
    def _load(self, rel: str):
        now = time.time()
        with self._lock:
            hit = self._cache.get(rel)
            if hit and now - hit[0] < self.ttl:
                return hit[1]
        if self.data_dir:
            data = json.loads((self.data_dir / rel).read_text(encoding="utf-8"))
        else:
            r = self._client.get(f"{self.data_url}/{rel}")
            if r.status_code == 404:
                raise FileNotFoundError(rel)
            r.raise_for_status()
            data = r.json()
        with self._lock:
            self._cache[rel] = (now, data)
        return data

    def index(self) -> dict:
        return self._load("index.json")

    def browse(self) -> dict:
        return self._load("browse.json")

    def model_card(self) -> dict:
        return self._load("model_card.json")

    def status(self) -> dict:
        return self._load("status.json")

    def game(self, appid: int) -> dict | None:
        idx = self.index()
        shard = f"games/{appid % idx['shards']:02d}.json"
        try:
            return self._load(shard).get(str(appid))
        except FileNotFoundError:
            return None

    # ------------------------------------------------------------------ name search
    def _name_table(self) -> list:
        idx = self.index()
        if not self._names or self._names[0] != idx["as_of"]:
            self._names = (idx["as_of"], [(normalise(n), i, n, f) for i, n, f in idx["games"]])
        return self._names[1]

    def search(self, query: str, limit: int = 10) -> list[dict]:
        """Exact name first, then names starting with the query, then word matches, then substrings."""
        q = normalise(query)
        if not q:
            return []
        scored = []
        for norm, appid, name, flag in self._name_table():
            if norm == q:
                rank = 0
            elif norm.startswith(q):
                rank = 1
            elif f" {q}" in f" {norm}":
                rank = 2
            elif q in norm:
                rank = 3
            else:
                continue
            scored.append((rank, len(norm), appid, name, flag))
        scored.sort()
        return [{"appid": a, "name": n, "status": STATUS[f]} for _, _, a, n, f in scored[:limit]]


STATUS = {"f": "forecast", "s": "on_sale", "n": "no_history"}
