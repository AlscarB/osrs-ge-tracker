# osrs-ge-tracker

An automated data pipeline that collects Old School RuneScape Grand Exchange prices, player counts and game updates every hour, stores them in a MySQL-compatible database, and flags unusual market moves that line up with game updates.

> Work in progress. Full write-up, dashboard link and a "How I built it with Claude Code" section coming once the dashboard is live.

## Stack

- **Python** collectors, run hourly by **GitHub Actions**
- **TiDB Cloud Starter** (MySQL-compatible) database
- **SQL** for analysis and anomaly flags
- **Streamlit** dashboard

## Data sources

- [OSRS Wiki Real-time Prices API](https://oldschool.runescape.wiki/w/RuneScape:Real-time_Prices) (v2). Wiki content is licensed CC BY-NC-SA 3.0.
- Official OSRS world list (player counts)
- Official OSRS news feed (game updates)

Old School RuneScape is a trademark of Jagex Ltd. This project is not affiliated with Jagex.

## Setup

```
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # then fill in your values
python -m tracker.setup_db
```
