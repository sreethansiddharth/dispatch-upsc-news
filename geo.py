"""Countries -> states -> cities, from the free countriesnow.space API, cached on disk
so each country / state is only ever downloaded once."""
import json
import os
import threading
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://countriesnow.space/api/v0.1"
_lock = threading.Lock()
_path = Path(os.getenv("DATA_DIR", "data")) / "geo.json"
_db: dict = {"countries": [], "states": {}, "cities": {}}
if _path.exists():
    try:
        _db = json.loads(_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - corrupt cache: start fresh
        pass


def _save():
    _path.parent.mkdir(exist_ok=True)
    _path.write_text(json.dumps(_db, ensure_ascii=False), encoding="utf-8")


def _get(path: str, **params) -> dict:
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}" if params else f"{BASE}{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "MorningNewsBriefing/1.0"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.loads(r.read().decode("utf-8"))


def countries() -> list[dict]:
    with _lock:
        if not _db["countries"]:
            data = _get("/countries/iso")["data"]
            _db["countries"] = sorted(
                ({"name": c["name"], "iso2": c["Iso2"]} for c in data if c.get("name") and c.get("Iso2")),
                key=lambda c: c["name"],
            )
            _save()
        return _db["countries"]


def iso2(country: str) -> str | None:
    return next((c["iso2"] for c in countries() if c["name"] == country), None)


def states(country: str) -> list[str]:
    with _lock:
        if country not in _db["states"]:
            r = _get("/countries/states/q", country=country)
            raw = [] if r.get("error") else (r.get("data") or {}).get("states") or []
            _db["states"][country] = sorted({s["name"] for s in raw if s.get("name")})
            _save()
        return _db["states"][country]


def cities(country: str, state: str = "") -> list[str]:
    """Cities of a state; for countries with no state list, the country's cities."""
    key = f"{country}|{state}"
    with _lock:
        if key not in _db["cities"]:
            if state:
                r = _get("/countries/state/cities/q", country=country, state=state)
            else:
                r = _get("/countries/cities/q", country=country)
            data = [] if r.get("error") else r.get("data") or []
            _db["cities"][key] = sorted({c for c in data if isinstance(c, str) and c.strip()})
            _save()
        return _db["cities"][key]
