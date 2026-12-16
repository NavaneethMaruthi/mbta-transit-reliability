"""
Findings across every service day built by run_all_days.py.

Day types:
  - diversion: more than 50 mid-line turnarounds that day (detected from
    the data: trains reversing somewhere other than Alewife, Ashmont or
    Braintree). Split into weekday and weekend.
  - holiday: 26 and 27 Nov 2026 (Thanksgiving and the day after), from
    the calendar. The daily summary supports it: Sunday-like volumes.
  - weekday / weekend: everything else, INCLUDING days with bad service.
    Days are excluded only for running a different service plan, never
    for running badly.

Headways are measured between departures at the same platform on the same
day, against the typical (median) gap for that platform and day type:
  - bunched:  shorter than half the median
  - big gap:  longer than 1.5 times the median

Usage, from the project folder:
    python analysis/weekday_report.py
"""

import duckdb

EVENTS = "data/derived/red_events_*.parquet"
STOPS = "data/gtfs/2026-11-22/stops.txt"
DIVERSION_THRESHOLD = 50

con = duckdb.connect()
con.sql("SET TimeZone = 'America/New_York'")

con.sql(f"""
CREATE TABLE ev AS
SELECT
    *,
    CAST(regexp_extract(filename, '(\\d{{4}}-\\d{{2}}-\\d{{2}})', 1) AS DATE) AS day
FROM read_parquet('{EVENTS}', filename = true)
""")

con.sql(f"""
CREATE TABLE day_types AS
SELECT
    day,
    CASE
        WHEN day IN (DATE '2026-11-26', DATE '2026-11-27') THEN 'holiday'
        WHEN count(*) FILTER (WHERE is_turnaround AND NOT is_terminal_station)
             > {DIVERSION_THRESHOLD}
            THEN CASE WHEN isodow(day) >= 6
                      THEN 'diversion weekend' ELSE 'diversion weekday' END
        WHEN isodow(day) >= 6 THEN 'weekend'
        ELSE 'weekday'
    END AS day_type
FROM ev
GROUP BY day
""")

con.sql(f"""
CREATE TABLE headways AS
WITH departures AS (
    SELECT day, stop_id, departure_ts
    FROM ev
    WHERE kind IN ('stopped', 'passed')
      AND NOT is_turnaround
      AND NOT is_terminal_station
      AND departure_ts IS NOT NULL
),
gaps AS (
    SELECT
        d.day,
        d.stop_id,
        d.departure_ts,
        date_diff(
            'second',
            lag(d.departure_ts) OVER (PARTITION BY d.day, d.stop_id
                                      ORDER BY d.departure_ts),
            d.departure_ts
        ) AS headway_s
    FROM departures d
)
SELECT
    g.day,
    t.day_type,
    g.stop_id,
    s.stop_name,
    s.platform_name           AS toward,
    hour(g.departure_ts)      AS local_hour,
    g.headway_s
FROM gaps g
JOIN day_types t USING (day)
JOIN read_csv('{STOPS}', all_varchar = true, quote = '"', escape = '"') s
  USING (stop_id)
WHERE g.headway_s IS NOT NULL
  AND g.headway_s < 3600
""")

print("Days by type:")
con.sql("""
    SELECT day_type, count(*) AS days, min(day) AS first, max(day) AS last
    FROM day_types
    GROUP BY day_type
    ORDER BY days DESC
""").show()

print("Morning rush (7-9 am), all normal weekdays: most uneven platforms")
con.sql("""
WITH peak AS (
    SELECT * FROM headways
    WHERE day_type = 'weekday' AND local_hour >= 7 AND local_hour < 9
),
typical AS (
    SELECT stop_id, median(headway_s) AS med
    FROM peak
    GROUP BY stop_id
)
SELECT
    p.stop_name,
    p.toward,
    count(DISTINCT p.day)                                 AS days,
    count(*)                                              AS trains,
    round(t.med / 60, 1)                                  AS median_min,
    round(quantile_cont(p.headway_s, 0.9) / 60, 1)        AS p90_min,
    round(100 * avg((p.headway_s < 0.5 * t.med)::INT))    AS pct_bunched,
    round(100 * avg((p.headway_s > 1.5 * t.med)::INT))    AS pct_big_gap
FROM peak p
JOIN typical t USING (stop_id)
GROUP BY p.stop_name, p.toward, t.med
HAVING count(*) >= 100
ORDER BY pct_bunched + pct_big_gap DESC, p90_min DESC
LIMIT 15
""").show()

print("Branch-merge test, 7 am - 7 pm: downtown platforms by day type")
con.sql("""
WITH daytime AS (
    SELECT * FROM headways
    WHERE local_hour >= 7 AND local_hour < 19
      AND stop_name IN ('Park Street', 'Downtown Crossing')
),
typical AS (
    SELECT stop_id, day_type, median(headway_s) AS med
    FROM daytime
    GROUP BY stop_id, day_type
)
SELECT
    d.stop_name,
    d.toward,
    d.day_type,
    count(DISTINCT d.day)                                 AS days,
    count(*)                                              AS trains,
    round(t.med / 60, 1)                                  AS median_min,
    round(100 * avg((d.headway_s < 0.5 * t.med)::INT))    AS pct_bunched,
    round(100 * avg((d.headway_s > 1.5 * t.med)::INT))    AS pct_big_gap,
    round(100 * avg((d.headway_s < 0.5 * t.med
                     OR d.headway_s > 1.5 * t.med)::INT)) AS pct_irregular
FROM daytime d
JOIN typical t USING (stop_id, day_type)
GROUP BY d.stop_name, d.toward, d.day_type, t.med
ORDER BY d.stop_name, d.toward,
         CASE d.day_type
             WHEN 'weekday' THEN 1 WHEN 'diversion weekday' THEN 2
             WHEN 'weekend' THEN 3 WHEN 'diversion weekend' THEN 4
             ELSE 5 END
""").show(max_rows=40)
