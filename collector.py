"""Check one flight's price, save it, and send a phone alert at the target price.

Uses only the Python standard library (Python 3.9+).
Settings live in config.json. Secrets come from environment variables:
    SERPAPI_KEY   your SerpApi key
    NTFY_TOPIC    your private ntfy topic name

Usage:
    python collector.py               check the price once
    python collector.py --test-alert  send a test notification (uses no search)
"""
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    trip TEXT, day TEXT, checked_at TEXT, price REAL, source TEXT,
    PRIMARY KEY (trip, checked_at, source)
);
CREATE TABLE IF NOT EXISTS searches (searched_at TEXT);
CREATE TABLE IF NOT EXISTS alerts (trip TEXT PRIMARY KEY, price REAL, target REAL);
"""


def load_config(path):
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    if not cfg.get("outbound_date"):
        sys.exit("Set outbound_date in config.json first, for example 2027-06-15.")
    try:
        outbound = date.fromisoformat(cfg["outbound_date"])
        inbound = date.fromisoformat(cfg["return_date"]) if cfg.get("return_date") else None
    except ValueError:
        sys.exit("Dates in config.json must look like 2027-06-15.")
    if inbound and inbound < outbound:
        sys.exit("return_date is before outbound_date in config.json.")
    target = cfg.get("target_price")
    if target is not None and (isinstance(target, bool) or not isinstance(target, (int, float))):
        sys.exit("target_price must be a plain number, without quotes or a currency sign.")
    return cfg


def trip_id(cfg):
    """Prices are only comparable for the same route, dates, currency and stops."""
    return "|".join(str(cfg.get(k) or "-") for k in (
        "origin", "destination", "outbound_date", "return_date", "currency", "max_stops"))


def fetch(cfg, api_key):
    params = {
        "engine": "google_flights",
        "departure_id": cfg["origin"],
        "arrival_id": cfg["destination"],
        "outbound_date": cfg["outbound_date"],
        "type": "1" if cfg.get("return_date") else "2",  # 1 round trip, 2 one way
        "currency": cfg["currency"],
        "hl": "en",
        "api_key": api_key,
    }
    if cfg.get("return_date"):
        params["return_date"] = cfg["return_date"]
    if cfg.get("max_stops") is not None:
        params["stops"] = str(cfg["max_stops"] + 1)  # SerpApi: 1 nonstop, 2 up to one stop
    url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=90) as response:
        return json.load(response)


def lowest_price(data):
    flights = data.get("best_flights", []) + data.get("other_flights", [])
    prices = [f["price"] for f in flights if isinstance(f.get("price"), (int, float))]
    if prices:
        return min(prices)
    return data.get("price_insights", {}).get("lowest_price")


def send_alert(topic, title, message, link=None):
    body = {"topic": topic, "title": title, "message": message, "priority": 4}
    if link:
        body["click"] = link
    request = urllib.request.Request(
        "https://ntfy.sh", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30):
        pass


def save(db, trip, price, history, now):
    for stamp, old_price in history:
        when = datetime.fromtimestamp(stamp, timezone.utc)
        db.execute("INSERT OR IGNORE INTO prices VALUES (?, ?, ?, ?, 'history')",
                   (trip, when.date().isoformat(), when.isoformat(), old_price))
    db.execute("INSERT OR REPLACE INTO prices VALUES (?, ?, ?, ?, 'live')",
               (trip, now.date().isoformat(), now.isoformat(), price))
    db.commit()


def alert_needed(db, trip, price, target):
    """Alert once per dip, then again only if it gets cheaper or the target changes."""
    if target is None:
        return False
    if price > target:
        db.execute("DELETE FROM alerts WHERE trip = ?", (trip,))
        db.commit()
        return False
    last = db.execute("SELECT price, target FROM alerts WHERE trip = ?", (trip,)).fetchone()
    return last is None or price < last[0] or target != last[1]


def run(cfg, db, api_key, topic, now=None):
    now = now or datetime.now(timezone.utc)
    if date.fromisoformat(cfg["outbound_date"]) < now.date():
        print("The departure date has passed. Update config.json.")
        return
    month = now.strftime("%Y-%m")
    used = db.execute("SELECT COUNT(*) FROM searches WHERE searched_at LIKE ?",
                      (month + "%",)).fetchone()[0]
    if used >= cfg["monthly_search_cap"]:
        print(f"Monthly cap reached ({used} searches). Skipping this check.")
        return
    db.execute("INSERT INTO searches VALUES (?)", (now.isoformat(),))
    db.commit()

    data = fetch(cfg, api_key)
    if data.get("error"):
        raise RuntimeError(f"SerpApi: {data['error']}")
    price = lowest_price(data)
    if price is None:
        raise RuntimeError("No price came back for these dates.")

    insights = data.get("price_insights", {})
    trip = trip_id(cfg)
    save(db, trip, price, insights.get("price_history") or [], now)
    route = f"{cfg['origin']} to {cfg['destination']}"
    level = insights.get("price_level")
    print(f"{route}: {price} {cfg['currency']}" + (f" (Google rates this {level})" if level else ""))

    target = cfg.get("target_price")
    if alert_needed(db, trip, price, target):
        dates = cfg["outbound_date"] + (f" to {cfg['return_date']}" if cfg.get("return_date") else "")
        send_alert(topic, f"{route}: {price} {cfg['currency']}",
                   f"At or below your target of {target}. Travel dates: {dates}.",
                   data.get("search_metadata", {}).get("google_flights_url"))
        # Recorded only after sending, so a failed alert is retried next time.
        db.execute("INSERT OR REPLACE INTO alerts VALUES (?, ?, ?)", (trip, price, target))
        db.commit()
        print("Alert sent.")


def main():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        sys.exit("Set the NTFY_TOPIC environment variable.")
    try:
        if "--test-alert" in sys.argv:
            send_alert(topic, "Flight tracker test", "Notifications are working.")
            print("Test alert sent.")
            return
        api_key = os.environ.get("SERPAPI_KEY", "").strip()
        if not api_key:
            sys.exit("Set the SERPAPI_KEY environment variable.")
        cfg = load_config(HERE / "config.json")
        db = sqlite3.connect(HERE / "prices.db")
        try:
            db.executescript(SCHEMA)
            run(cfg, db, api_key, topic)
        finally:
            db.close()
    except (urllib.error.URLError, TimeoutError, RuntimeError) as error:
        sys.exit(f"Check failed: {error}")


if __name__ == "__main__":
    main()
