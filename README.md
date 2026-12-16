# OSRS Grand Exchange Tracker

**Live dashboard: [alscar-ge-tracker.streamlit.app](https://alscar-ge-tracker.streamlit.app)**

An automated data pipeline that collects Old School RuneScape's Grand Exchange prices, player counts and game updates every hour, stores them in a cloud MySQL-compatible database, and uses SQL to detect unusual market moves and line them up with the game updates that caused them. A second pipeline follows a panel of 1,750 players (mains and ironmen) every day to show what the player base is training and which bosses they're killing.

It runs entirely on free tiers, with no computer of mine switched on: GitHub Actions collects the data, TiDB Cloud stores it, and Streamlit Community Cloud hosts the dashboard.

![Market page](docs/screenshots/market.png)

---

## What it does

- **Collects every hour:** average buy and sell prices and trade volumes for the 300 most-traded items, plus the total number of players online.
- **Collects every day:** the full item list (about 4,700 items) and new posts from the official news feed.
- **Started with a year of history:** a one-off backfill loaded about 105,000 daily price rows and every news post since the start of 2025, so the analysis worked from day one instead of after months of waiting.
- **Goes back to 2015:** a second backfill loads every tracked item's official GE guide price since 2015 (about 1.2 million rows) from the Weird Gloop API, topped up weekly. A long-run GE index built from it shows how the whole market has moved over 10+ years, with game updates marked back to 2015.
- **Analyses in SQL:** price movers, volatility, flipping margins after the 2% GE tax, and before-and-after comparisons for every game update.
- **Detects anomalies:** volume spikes (z-scores against each item's previous 7 days) and unusual daily price moves (scaled to each item's own normal volatility), automatically linked to any game update in the 2 days before them.
- **Follows player training:** every day it reads the stats of a 1,750-player panel from Wise Old Man, works out what each player gained, and stores group totals per skill and boss. The dashboard splits skill focus into combat and non-combat, compares very experienced players with more casual ones, and compares mains with each type of ironman.
- **Monitors itself:** every job run is logged with its status, row count and any error, and the dashboard has a pipeline health page.

## What the data found

A few real results from the first scan of the year's history:

- **"The Blood Moon Rises" (30 June 2026)** pushed Twinflame staff up **69%** in the 2 days after release, with Harmonised orb and Nightmare staff also jumping, while dragon arrows fell. The SQL found and linked all of these to the update on its own.
- **The Halloween Event 2026** sent Ascension shards up **190%**.
- **Item sets move together.** The Justiciar legguards, faceguard, chestguard and full set all rose between 21% and 32% over the same 24 hours.
- **New items crash after launch.** Items released in "The Fractured Archive" (October 2026) fell 57% to 89% in their first days, as early high prices on thin trading gave way to normal supply.

Across the year, detection flagged **442 unusual moves across 300 items**, and **158** of them lined up with a game update.

From the first days of player training data (early, so still a small sample):

- **Combat and non-combat are almost even:** 51% to 49% of all XP, once Hitpoints is left out (it comes automatically with combat, so it would double count).
- **Sailing, the newest skill, is being grinded hard:** about 157,000 XP per player-day, against about 88,000 for Slayer.
- **Total kills can mislead.** Brutus was the 3rd most-killed boss but from only 3 player-days, so the dashboard ranks bosses by how many players fought them, not by total kills.

![Training page](docs/screenshots/training.png)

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
        M["Wise Old Man API"]
    end
    subgraph Actions["GitHub Actions (free, scheduled)"]
        H["Hourly: prices, player counts, daily rollup, flag detection"]
        D["Daily: item list, news. Weekly: re-rank top 300, backfill new items"]
        P["Daily: player panel snapshot, gains summary, cleanup, top-up"]
    end
    DB[("TiDB Cloud (MySQL compatible)")]
    S["Streamlit dashboard"]
    W --> H
    J --> H
    W --> D
    N --> D
    M --> P
    H --> DB
    D --> DB
    P --> DB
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

Plus `player_counts` (total online per hour), `collector_runs` (a log of every job run), and three tables for player training: `tracked_players` (the panel), `player_snapshots` (raw stats, kept 14 days) and `daily_player_gains` (permanent group totals). The full schema, with a comment on every decision, is in [`sql/schema.sql`](sql/schema.sql).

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

### Player training data

**Where it comes from, and where it doesn't.** The obvious source is Jagex's official hiscores, but their `robots.txt` asks automated tools not to access those pages. So this project respects that and uses [Wise Old Man](https://wiseoldman.net) (WOM) instead, which offers an official, documented API for player stats. It only **reads** WOM's existing snapshots: it never triggers WOM's "update player" feature, because that would just mean scraping the hiscores through a middleman.

**The panel.** 1,000 regular accounts, 250 from each of 4 bands of WOM's hours-played leaderboard (top 10k, 10k to 100k, 100k to 500k, and 500k+), plus 250 each of standard, hardcore and ultimate ironmen, sampled from across each type's own leaderboard. Ironmen can't use the Grand Exchange, so comparing them with mains shows how much of mains' training is shaped by being able to buy supplies. Adding the ironman groups needed a change to a live table whose primary key includes the group name, so I added a small migrations system (`tracker/migrate.py`, `sql/migrations/`) and used a copy-and-swap: build a new table, copy every row, swap the names, drop the old one. Each band is sampled from many random points rather than one block, so the players aren't all near-identical. Players are tracked by WOM's permanent ID, so name changes don't break anything. A player who disappears from WOM (3 days missing) or stops updating (30 days) is retired and automatically replaced.

**From snapshots to gains.** `LAG()` compares each snapshot with the same player's previous one, metric by metric. Gains are skipped when there's no previous value (a player newly ranked in a skill would otherwise look like they gained their whole total in a day), and when they're negative (XP and kills can't go down, so that's bad data).

**A retention policy that never loses a gain.** Raw snapshots are about 60,000 rows a day, so they're only kept for 14 days, and `daily_player_gains` is the permanent record. The catch: a gain needs the snapshot before it, and the summary re-builds the last 3 days to catch late data. Deleting every snapshot over 14 days old would sometimes remove the starting point of a gain that's still being re-calculated, and that gain would silently vanish. So [`sql/cleanup_snapshots.sql`](sql/cleanup_snapshots.sql) only deletes a snapshot once the next one after it is outside the re-build window. A test confirms the totals come out identical before and after cleanup.

**Privacy.** Player names are stored only so the panel knows who to look up. The dashboard only ever shows group totals, never an individual player's activity.

---

## Problems I hit and how I fixed them

Real bugs from building this, and what each one taught me.

**1. A 10-minute job took hours.** The history backfill was meant to take about 10 minutes but was still running hours later. PyMySQL's `executemany()` only sends rows in one big batch when *every* value in the `INSERT` is a `%s` placeholder. My query had the word `'backfill'` typed directly into it, so PyMySQL silently fell back to sending rows one at a time. With the database in Singapore, that meant about 100,000 separate round trips. Passing every value as a placeholder fixed it.

**2. "Lost connection to MySQL server."** The job logger opened a database connection at the start of each job and reused it at the end. During the long backfill that connection sat idle for minutes, and TiDB Cloud closed it. The lesson: cloud databases close idle connections, so don't hold one open while you aren't using it. The logger now opens a short connection for each write.

**3. SQL that worked locally failed in the cloud.** `INTERVAL (365 + 8) DAY` runs fine on MySQL and MariaDB, but TiDB's parser only accepts a plain number there. Python now does the addition and passes the finished number in.

**4. Duplicate news posts.** The same update arrived from both the official feed and the wiki with slightly different titles ("The Graveyard **|** Quest Month Week IV" vs "The Graveyard **–** Quest Month Week IV") and sometimes dates 2 days apart. Comparing simplified titles (lowercase, punctuation removed) within a 3-day window fixed it. The official feed's date wins when the two disagree.

**5. Least privilege for the dashboard.** The dashboard connects with its own database user that only has `SELECT` permission. Even if its password leaked, nobody could change or delete data with it.

**6. The same lesson, in a new form.** Problem 2 taught me not to hold an idle database connection. The player panel still broke the rule in a less obvious way: without an API key, it has to pause for about half an hour when it hits WOM's hourly limit, and it kept its database connection open through that pause. TiDB closed it, and the next save failed. The fix was to separate the work: fetch a batch of 25 players from WOM with **no** connection open, then open a fresh connection just long enough to save them. Every snapshot saved before the crash was safe, because each one was committed as it finished.

**7. "Re-run" isn't "run again".** After fixing problem 6, the next attempt failed in exactly the same way. GitHub's "Re-run jobs" button replays the **original commit**, so it was still running the old code. Starting a fresh run with "Run workflow" picked up the fix. The clue was in the traceback: the error pointed to a line that no longer existed in the new version.

**8. "Hourly" wasn't hourly.** GitHub's scheduled workflows are "best effort": they can be delayed or dropped when GitHub is busy. Asking for a run every 30 minutes still only got about two runs a **day**, so player counts had gaps of 8 to 12 hours and the 24-hour price change often had nothing to compare. The fix was to stop relying on GitHub's timer. A free outside timer ([cron-job.org](https://cron-job.org)) now starts the workflow through GitHub's API every hour, using a fine-grained token that can only start workflows on this one repo. GitHub's own schedule stays on as a backup, and each run looks back 12 hours, so the occasional missed run's prices are still filled in. The lesson: a free scheduler is fine for "roughly daily" jobs, but anything that needs to run on time needs a trigger you can rely on.

**9. A slow dashboard, measured instead of guessed.** Pages took several seconds to load. Rather than guess, I wrote a timing script (`tracker/time_queries.py`) that times opening a connection, a single round trip, and every view. It showed two separate problems:
- Opening a connection took about **1 second** (encryption set-up across the ocean to Singapore), but a query on an open connection took about **0.1s**. The dashboard was opening a fresh connection for every query, so a page with 6 queries spent most of its time just connecting. The fix was a small **connection pool** (finished connections are reused), plus running each page's queries **at the same time** in background threads, and drawing each section as soon as its own data arrives. In a test with a simulated slow network, the Market page went from 5.2s to 0.6s.
- One view, `v_update_top_movers`, took **6.6 seconds**, because it compares every item before and after every update for a year. Every other view took about one round trip. Its answer only changes when new daily prices arrive, so the hourly job now works it out once and saves it into a table (`update_top_movers`), which the Updates page reads instead. This is called **materialising** a view. The refresh clears and refills the table inside one transaction, so visitors never see it half-empty.

The lesson: measure first. The two fixes are completely different, and only one of them was about SQL.

**10. An index that measured its own maths.** The first version of the GE index showed the market falling 37% in a year, which didn't look right. To test it, I simulated a market where no price ever really changes, only random day-to-day wobble, with people trading more when an item spikes. My index said that flat market **fell 69%**. Two mistakes were adding up:
- Each item was weighted by **yesterday's** GP traded. After a spike, the item got extra weight on exactly the day its price fell back, so falls counted heavy and rises counted light. The fix: weight by the item's average over the 30 days *before* yesterday.
- It chained plain % changes. 100 to 103 and back to 100 is +3% then -2.9%, and that mismatch builds up over a year. The fix: **log changes**, where up and back down cancel out exactly.

I also left each item's first 14 days out of the index, because brand-new items crash or surge while they find their price. After the fixes, the same simulated flat market reads 100.0, and the SQL matches a separate pandas version exactly. The lesson: test a metric on data where you already *know* the right answer before trusting it on real data.

### Known limitations

- Prices are **hourly averages** from the wiki's API, not live order book offers.
- Update impact compares the 2 days before and after each update, so it shows what **lined up with** an update, not proof that the update **caused** it.
- New items have no "before" price, and their launch prices are often unstable, so their swings say more about price discovery than about the update itself.
- Volume spike detection only has 7 days of hourly history from the backfill, so it builds a fuller picture as more hourly data comes in.
- The player panel is made of players **tracked on Wise Old Man**, who are probably more engaged than the average player. It shows what active players are doing, not everyone.
- WOM only takes a new snapshot when something updates a player, so a gain can cover several days and is dated to the later snapshot. That's why training is shown as weekly totals, not daily ones.
- The **long-run index (since 2015)** uses Jagex's daily guide price, which is smoothed and lags the real market, and Jagex's volumes only start in late 2018. Before then each item's weight is an estimate (its first month of real volume). It also only follows **today's** tracked items (survivorship bias): items that were big years ago but have since faded aren't in it. Treat the early years as a rough shape.
- Weekly "players" counts are really **player-days**: someone training Slayer on 3 days counts 3 times. It's still a fair measure of popularity.

---

## How I built it with Claude

I built this project working with Claude (Anthropic's AI assistant) as a pair programmer, over a weekend.

**What I did:**
- Chose the project and what it should answer, and approved every design before any code was written: the data sources, the database choice, the table design, the detection rules and the dashboard layout.
- Set up and ran everything for real: the TiDB database, the GitHub repo and secrets, the Actions schedules, the read-only database user and the Streamlit deployment.
- Ran every script against the live database and reported back the output, errors and screenshots. That's how the bugs above were found. The TiDB `INTERVAL` problem and the duplicate news posts only showed up on real data.
- Ran the diagnostic queries when something looked off. For example, a query showing the raw bytes of the duplicate titles proved one used a dash and the other a pipe, which pinned down the fix.
- Pushed for the OSRS look with real item sprites, and questioned steps that didn't make sense (like cloning a repo when the files already existed locally).
- Extended the project with player training, asking how the panel would handle players who go inactive (which led to the automatic retire-and-replace design) and asking for combat and non-combat skills to be shown separately.
- Requested a Wise Old Man API key, and ran and monitored the long panel jobs, reporting each failure back with its traceback.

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

For player training (optional):

```
python -m tracker.migrate            # apply any database changes in sql/migrations/
python -m tracker.refresh_update_movers   # fill the saved Updates-page table (hourly after this)
python -m tracker.backfill_history   # GE guide prices back to 2015 (weekly top-up after this)
python -m tracker.refresh_index_history   # build the long-run GE index from them
python -m tracker.backfill_updates --from-year 2015   # game updates back to 2015
python -m tracker.build_panel        # pick the 1,750-player panel from Wise Old Man
python -m tracker.collect_panel      # first snapshot (about 2 hours without a WOM key)
python -m tracker.summarise_panel    # after a second snapshot, work out the gains
```

For the schedules, add `TIDB_HOST`, `TIDB_USER`, `TIDB_PASSWORD` and `CONTACT` as repository secrets, plus `WOM_API_KEY` if you have one (it cuts the daily panel run from about 2 hours to about 12 minutes). The workflows in `.github/workflows/` take it from there.

### Reliable hourly runs

GitHub's built-in schedule skips most runs (problem 8), so the hourly collector is started from outside:

1. On GitHub, create a **fine-grained personal access token** with access to this repo only and one permission: **Actions: Read and write**.
2. On [cron-job.org](https://cron-job.org), create a job that runs at minute 7 of every hour:
   - URL: `https://api.github.com/repos/<you>/osrs-ge-tracker/actions/workflows/hourly.yml/dispatches`
   - Method: `POST`
   - Headers: `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `Content-Type: application/json`
   - Body: `{"ref":"main"}`

GitHub replies `204 No Content` when it accepts the request.

For the dashboard:

```
pip install -r dashboard/requirements.txt
copy .streamlit\secrets.toml.example .streamlit\secrets.toml   # use a read-only user
streamlit run dashboard/app.py
```

### Project layout

```
.github/workflows/   hourly collector, daily maintenance, daily player panel, weekly keep-alive
sql/                 schema, analysis views, daily rollup, flag detection
tracker/             Python collectors (one job per file) and shared helpers
dashboard/           Streamlit app, with one file per page in views/
docs/screenshots/    images for this README
```

---

## Credits

- Prices and item data: the [OSRS Wiki Real-time Prices API](https://oldschool.runescape.wiki/w/RuneScape:Real-time_Prices). Wiki content is licensed [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/). Item images are loaded from the OSRS Wiki.
- Long-run GE guide price history: the [Weird Gloop](https://api.weirdgloop.org) exchange API, as documented on the [RuneScape Wiki](https://runescape.wiki/w/RuneScape:Grand_Exchange_Market_Watch/Usage_and_APIs).
- Player counts and news: the official [Old School RuneScape website](https://oldschool.runescape.com).
- Player training stats: [Wise Old Man](https://wiseoldman.net), through its public API.
- Old School RuneScape is a trademark of Jagex Ltd. This project is not affiliated with or endorsed by Jagex.

The code in this repo is released under the [MIT License](LICENSE).
