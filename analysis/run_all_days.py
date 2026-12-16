"""
Build stop events for every complete service day collected so far, then
print one summary line per day.

A service day (3 am to 3 am Boston time) is complete once 3 am the next
morning has passed, so the last day built is yesterday's.

The summary's "midline_turnarounds" column counts trains reversing
somewhere other than Alewife, Ashmont or Braintree. On a normal day it is
near zero; a high count means a diversion or disruption, detected from the
data rather than from a list of known events.

Usage, from the project folder:
    python analysis/run_all_days.py
"""

import subprocess
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import duckdb

FIRST_DAY = date(2026, 11, 8)

now_boston = datetime.now(ZoneInfo("America/New_York"))
last_complete = (now_boston - timedelta(hours=3)).date() - timedelta(days=1)

day = FIRST_DAY
failures = []
while day <= last_complete:
    result = subprocess.run(
        [sys.executable, "analysis/stop_events.py", day.isoformat()],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        print(f"{day}  ok", flush=True)
    else:
        print(f"{day}  FAILED", flush=True)
        failures.append((day, result.stderr.strip().splitlines()[-1:]))
    day += timedelta(days=1)

for failed_day, last_line in failures:
    print(f"\n{failed_day} error: {last_line}")

print("\nOne line per service day:")
duckdb.sql("""
    WITH ev AS (
        SELECT
            *,
            CAST(regexp_extract(filename, '(\\d{4}-\\d{2}-\\d{2})', 1) AS DATE) AS day
        FROM read_parquet('data/derived/red_events_*.parquet', filename = true)
    )
    SELECT
        day,
        dayname(day)                                                  AS weekday,
        count(DISTINCT vehicle_id)                                    AS trains,
        count(*)                                                      AS visits,
        count(*) FILTER (WHERE is_turnaround AND NOT is_terminal_station)
                                                                      AS midline_turnarounds
    FROM ev
    GROUP BY day
    ORDER BY day
""").show(max_rows=100)
