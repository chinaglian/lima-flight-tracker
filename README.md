# Lima to Madrid price tracker

Checks the lowest LIM to MAD fare every 3 hours, saves it, and sends an iPhone
notification when it reaches your target.

## 1. Fill in config.json

| Setting | Meaning |
|---|---|
| `outbound_date` | Departure date, such as `"2027-06-15"` |
| `return_date` | Return date, or `null` for one way |
| `target_price` | Alert at or below this number, such as `750`. `null` only collects prices |
| `max_stops` | `0` for nonstop, `1` for up to one stop, `null` for any |
| `currency` | `"USD"`, `"PEN"` or `"EUR"` |

For a return trip, the price should be the round-trip total. SerpApi's page does not
say so outright, so compare your first result with Google Flights.

## 2. Set up notifications

Install **ntfy** from the App Store and subscribe to a long, random topic name
that nobody could guess. Anyone who knows the name can read the alerts.

## 3. Get a SerpApi key

Sign up for the free plan at serpapi.com and copy your key. Never put it in
config.json or any other file here.

## 4. Put it on GitHub

1. Create a **private** repository and add these files, keeping the
   `.github/workflows` folder. It is hidden by default on a Mac: press
   Cmd+Shift+. in Finder to see it.
2. Under Settings > Secrets and variables > Actions, add two secrets:
   `SERPAPI_KEY` and `NTFY_TOPIC`.
3. Under Actions > Check flight price > Run workflow, tick the test box and run
   it. Your phone should get a notification.
4. Run it again without the box to record the first price.

After that it runs by itself. Prices are saved in `prices.db`, a SQLite file.

## Look at the data

    SELECT day, MIN(price) FROM prices GROUP BY trip, day ORDER BY day;

## Run it on your computer instead

    export SERPAPI_KEY=...
    export NTFY_TOPIC=...
    python3 collector.py
