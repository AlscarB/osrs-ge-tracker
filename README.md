# OSRS Grand Exchange Tracker

**Live dashboard: [alscar-ge-tracker.streamlit.app](https://alscar-ge-tracker.streamlit.app)**

An automated data pipeline that collects Old School RuneScape's Grand Exchange prices, player counts and game updates every hour, stores them in a cloud MySQL-compatible database, and uses SQL to detect unusual market moves and line them up with the game updates that caused them.

It runs entirely on free tiers, with no computer of mine switched on: GitHub Actions collects the data, TiDB Cloud stores it, and Streamlit Community Cloud hosts the dashboard.

![Market page](docs/screenshots/market.png)

---

## What it does

- **Collects every hour:** average buy and sell prices and trade volumes for the 300 most-traded items, plus the total number of players online.
- **Collects every day:** the full item list (about 4,700 items) and new posts from the official news feed.
- **Started with a year of history:** a one-off backfill loaded about 105,000 daily price rows and every news post since the start of 2025, so the analysis worked from day one instead of after months of waiting.
- **Analyses in SQL:** price movers, volatility, flipping margins after the 2% GE tax, and before-and-after comparisons for every game update.
- **Detects anomalies:** volume spikes (z-scores against each item's previous 7 days) and unusual daily price moves (scaled to each item's own normal volatility), automatically linked to any game update in the 2 days before them.
- **Monitors itself:** every job run is logged with its status, row count and any error, and the dashboard has a pipeline health page.

## What the data found

A few real results from the first scan of the year's history:

- **"The Blood Moon Rises" (30 June 2026)** pushed Twinflame staff up **69%** in the 2 days after release, with Harmonised orb and Nightmare staff also jumping, while dragon arrows fell. The SQL found and linked all of these to the update on its own.
- **The Halloween Event 2026** sent Ascension shards up **190%**.
- **Item sets move together.** The Justiciar legguards, faceguard, chestguard and full set all rose between 21% and 32% over the same 24 hours.
- **New items crash after launch.** Items released in "The Fractured Archive" (October 2026) fell 57% to 89% in their first days, as early high prices on thin trading gave way to normal supply.

Across the year, detection flagged **442 unusual moves across 300 items**, and **158** of them lined up with a game update.

| Item page, with update markers and flags on the chart | Update impact page |
|---|---|
| ![Item page](docs/screenshots/items.png) | ![Updates page](docs/screenshots/updates.png) |

---

## How it works

```mermaid
flowchart LR
    subgraph Sources
        W["OSRS Wiki prices API"]
        J["runescape.com world list"]
        N["OSRS news feed and wiki update history"]
    end
    subgraph Actions["GitHub Actions (free, scheduled)"]
        H["Hourly: prices, player counts, daily rollup, flag detection"]
        D["Daily: item list, news. Weekly: re-rank top 300, backfill new items"]
    end
    DB[("TiDB Cloud (MySQL compatible)")]
    S["Streamlit dashboard"]
    W --> H
    J --> H
    W --> D
    N --> D
    H --> DB
    D --> DB
    DB -- "read-only user" --> S
```

| Part | Tech | Why |
|---|---|---|
| Collectors | Python, `requests`, BeautifulSoup | Small scripts, one job each |
| Scheduler | GitHub Actions | Free for public repos, runs while my PC is off |
| Database | TiDB Cloud Starter | Free 5 GiB, speaks MySQL, reachable from GitHub and Streamlit |
| Analysis | SQL views and window functions | All the logic is readable in two `.sql` files |
| Dashboard | Streamlit, Plotly | Python-only web app with interactive charts |

### Database design

```mermaid
erDiagram
    items ||--o{ price_hourly : "priced every hour"
    items ||--o{ price_daily : "priced every day"
    items ||--o{ flags : "flagged in"
    game_updates |o--o{ flags : "linked to"

    items {
        INT item_id PK
        VARCHAR name
        INT buy_limit
        BOOLEAN is_tracked
    }
    price_hourly {
        INT item_id PK
        DATETIME ts PK
        DECIMAL avg_high
        DECIMAL avg_low
        BIGINT high_vol
        BIGINT low_vol
    }
    price_daily {
        INT item_id PK
        DATE day PK
        DECIMAL avg_high
        DECIMAL avg_low
        ENUM source
    }
    game_updates {
        INT update_id PK
        VARCHAR title
        DATETIME published_at
        VARCHAR url UK
    }
    flags {
        BIGINT flag_id PK
        INT item_id FK
        DATETIME ts
        ENUM flag_type
        DECIMAL score
        INT update_id FK
    }
```

Plus `player_counts` (total online per hour) and `collector_runs` (a log of every job run). The full schema, with a comment on every decision, is in [`sql/schema.sql`](sql/schema.sql).

Key decisions:

- **All times are stored in UTC** and only converted to Melbourne time for display. Daylight saving would otherwise create a duplicate hour in April and a missing one in October.
- **Composite primary keys** (item + hour) make every collector **idempotent**: running a job twice can never create duplicate rows, it just refreshes them. This is what makes it safe for each hourly run to re-fetch the last 3 hours, which fills any gap left by a late or skipped run.
- **Prices are `DECIMAL` and volumes are `BIGINT`.** Expensive items go past the 2.1 billion limit of a normal `INT`.
- **Daily rows are volume-weighted.** An hour with 500 trades counts more than an hour with 2, the same idea as VWAP (Volume Weighted Average Price) in stock markets.

### SQL highlights

All the analysis lives in [`sql/views.sql`](sql/views.sql) and [`sql/detect_flags.sql`](sql/detect_flags.sql). Some techniques used:

- **Window functions:** `LAG()` for day-on-day changes, `ROW_NUMBER()` to rank each update's top movers, and rolling averages over `ROWS BETWEEN 168 PRECEDING AND 1 PRECEDING` to compare every hour against the 7 days before it.
- **Z-scores in plain SQL:** standard deviation worked out as the square root of (average of x squared minus the average of x, squared). Plain `AVG` works as a window function on every MySQL-compatible database, while `STDDEV` doesn't.
- **Conditional aggregation:** `AVG(CASE WHEN ... THEN ... END)` gets "before" and "after" figures out of a single pass over the data.
- **Adaptive thresholds:** a price move is only flagged if it's bigger than **10% or 3 times that item's own typical daily movement**, whichever is larger. A 10% move is huge for a Twisted bow but a normal Tuesday for a cheap, jumpy item.
- **Idempotent inserts:** `INSERT ... ON DUPLICATE KEY UPDATE` and `INSERT IGNORE` with unique keys mean every job can safely re-run over overlapping time periods.

---

## Problems I hit and how I fixed them

Real bugs from building this, and what each one taught me.

**1. A 10-minute job took hours.** The history backfill was meant to take about 10 minutes but was still running hours later. PyMySQL's `executemany()` only sends rows in one big batch when *every* value in the `INSERT` is a `%s` placeholder. My query had the word `'backfill'` typed directly into it, so PyMySQL silently fell back to sending rows one at a time. With the database in Singapore, that meant about 100,000 separate round trips. Passing every value as a placeholder fixed it.

**2. "Lost connection to MySQL server."** The job logger opened a database connection at the start of each job and reused it at the end. During the long backfill that connection sat idle for minutes, and TiDB Cloud closed it. The lesson: cloud databases close idle connections, so don't hold one open while you aren't using it. The logger now opens a short connection for each write.

**3. SQL that worked locally failed in the cloud.** `INTERVAL (365 + 8) DAY` runs fine on MySQL and MariaDB, but TiDB's parser only accepts a plain number there. Python now does the addition and passes the finished number in.

**4. Duplicate news posts.** The same update arrived from both the official feed and the wiki with slightly different titles ("The Graveyard **|** Quest Month Week IV" vs "The Graveyard **–** Quest Month Week IV") and sometimes dates 2 days apart. Comparing simplified titles (lowercase, punctuation removed) within a 3-day window fixed it. The official feed's date wins when the two disagree.

**5. Least privilege for the dashboard.** The dashboard connects with its own database user that only has `SELECT` permission. Even if its password leaked, nobody could change or delete data with it.

### Known limitations

- Prices are **hourly averages** from the wiki's API, not live order book offers.
- Update impact compares the 2 days before and after each update, so it shows what **lined up with** an update, not proof that the update **caused** it.
- New items have no "before" price, and their launch prices are often unstable, so their swings say more about price discovery than about the update itself.
- Volume spike detection only has 7 days of hourly history from the backfill, so it builds a fuller picture as more hourly data comes in.

---

## How I built it with Claude

I built this project working with Claude (Anthropic's AI assistant) as a pair programmer, over a weekend.

**What I did:**
- Chose the project and what it should answer, and approved every design before any code was written: the data sources, the database choice, the table design, the detection rules and the dashboard layout.
- Set up and ran everything for real: the TiDB database, the GitHub repo and secrets, the Actions schedules, the read-only database user and the Streamlit deployment.
- Ran every script against the live database and reported back the output, errors and screenshots. That's how the bugs above were found. The TiDB `INTERVAL` problem and the duplicate news posts only showed up on real data.
- Ran the diagnostic queries when something looked off. For example, a query showing the raw bytes of the duplicate titles proved one used a dash and the other a pipe, which pinned down the fix.
- Pushed for the OSRS look with real item sprites, and questioned steps that didn't make sense (like cloning a repo when the files already existed locally).

**What Claude did:**
- Wrote the code, with comments explaining every decision in plain language, and delivered it in small batches I could review and run one at a time.
- Explained the reasoning behind each design choice, so I understand why the pipeline works the way it does, not just that it works.
- Tested each batch against a local database with fake data covering the edge cases before handing it over, then fixed the problems I found on the real database.

---

## Running it yourself

You'll need Python 3.12+, a free [TiDB Cloud](https://tidbcloud.com) Starter database, and (for the schedules) a GitHub repo.

```
python -m venv .venv
.venv\Scripts\activate              # on Mac or Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env              # then fill in your database login

python -m tracker.setup_db          # create tables and views
python -m tracker.collect_mapping   # load the item list
python -m tracker.rank_items        # pick the top 300 items
python -m tracker.backfill          # a year of price history (about 10 minutes)
python -m tracker.backfill_updates  # game update history
python -m tracker.collect_prices    # latest hourly prices
python -m tracker.rollup_daily --days 8
python -m tracker.detect_flags --days 365
```

For the hourly schedule, add `TIDB_HOST`, `TIDB_USER`, `TIDB_PASSWORD` and `CONTACT` as repository secrets. The workflows in `.github/workflows/` take it from there.

For the dashboard:

```
pip install -r dashboard/requirements.txt
copy .streamlit\secrets.toml.example .streamlit\secrets.toml   # use a read-only user
streamlit run dashboard/app.py
```

### Project layout

```
.github/workflows/   hourly collector, daily maintenance, weekly keep-alive
sql/                 schema, analysis views, daily rollup, flag detection
tracker/             Python collectors (one job per file) and shared helpers
dashboard/           Streamlit app, with one file per page in views/
docs/screenshots/    images for this README
```

---

## Credits

- Prices and item data: the [OSRS Wiki Real-time Prices API](https://oldschool.runescape.wiki/w/RuneScape:Real-time_Prices). Wiki content is licensed [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/). Item images are loaded from the OSRS Wiki.
- Player counts and news: the official [Old School RuneScape website](https://oldschool.runescape.com).
- Old School RuneScape is a trademark of Jagex Ltd. This project is not affiliated with or endorsed by Jagex.

The code in this repo is released under the [MIT License](LICENSE).
