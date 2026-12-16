"""
Where along the line does uneven spacing appear?

For each typical northbound (toward Alewife) Red Line pattern, lists every
platform in travel order with its headway irregularity, across all normal
weekdays, 7 am to 7 pm.

Two explanations for northbound bunching make different predictions:
  - merging:  branches fairly even, then a JUMP just after the junction
              at JFK/UMass (Andrew is the first shared station)
  - distance: irregularity RISES GRADUALLY along each branch, with no
              special jump at the junction

Station order comes from the GTFS timetable: each typical route pattern
names a representative trip, and its stop_times give the sequence.

Thresholds are relative to each platform's own typical (median) gap:
  - bunched:  shorter than half the median
  - big gap:  longer than 1.5 times the median

Usage, from the project folder:
    python analysis/irregularity_profile.py
"""

import duckdb

EVENTS = "data/derived/red_events_*.parquet"
GTFS = "data/gtfs/2026-11-22"
CSV = "all_varchar = true, quote = '\"', escape = '\"'"
DIVERSION_THRESHOLD = 50
HOLIDAYS = "DATE '2026-11-26', DATE '2026-11-27'"

con = duckdb.connect()
con.sql("SET TimeZone = 'America/New_York'")

con.sql(f"""
CREATE TABLE ev AS
SELECT
    *,
    CAST(regexp_extract(filename, '(\\d{{4}}-\\d{{2}}-\\d{{2}})', 1) AS DATE) AS day
FROM read_parquet('{EVENTS}', filename = true)
""")

# Normal weekdays only: not weekends, holidays or diversion days.
con.sql(f"""
CREATE TABLE weekdays AS
SELECT day
FROM ev
GROUP BY day
HAVING isodow(day) <= 5
   AND day NOT IN ({HOLIDAYS})
   AND count(*) FILTER (WHERE is_turnaround AND NOT is_terminal_station)
       <= {DIVERSION_THRESHOLD}
""")

con.sql("""
CREATE TABLE platform_stats AS
WITH departures AS (
    SELECT day, stop_id, departure_ts
    FROM ev
    WHERE day IN (SELECT day FROM weekdays)
      AND direction = 1
      AND kind IN ('stopped', 'passed')
      AND NOT is_turnaround
      AND NOT is_terminal_station
      AND departure_ts IS NOT NULL
),
gaps AS (
    SELECT
        stop_id,
        departure_ts,
        date_diff(
            'second',
            lag(departure_ts) OVER (PARTITION BY day, stop_id ORDER BY departure_ts),
            departure_ts
        ) AS headway_s
    FROM departures
),
daytime AS (
    SELECT *
    FROM gaps
    WHERE headway_s IS NOT NULL
      AND headway_s < 3600
      AND hour(departure_ts) >= 7
      AND hour(departure_ts) < 19
),
typical AS (
    SELECT stop_id, median(headway_s) AS med
    FROM daytime
    GROUP BY stop_id
)
SELECT
    d.stop_id,
    count(*)                                              AS trains,
    round(t.med / 60, 1)                                  AS median_min,
    round(100 * avg((d.headway_s < 0.5 * t.med)::INT))    AS pct_bunched,
    round(100 * avg((d.headway_s > 1.5 * t.med)::INT))    AS pct_big_gap,
    round(100 * avg((d.headway_s < 0.5 * t.med
                     OR d.headway_s > 1.5 * t.med)::INT)) AS pct_irregular
FROM daytime d
JOIN typical t USING (stop_id)
GROUP BY d.stop_id, t.med
""")

patterns = con.sql(f"""
    SELECT route_pattern_name, representative_trip_id
    FROM read_csv('{GTFS}/route_patterns.txt', {CSV})
    WHERE route_id = 'Red'
      AND route_pattern_typicality = '1'
      AND direction_id = '1'
    ORDER BY route_pattern_name
""").fetchall()

if not patterns:
    raise SystemExit("No typical northbound Red Line patterns found in route_patterns.txt")

for name, trip_id in patterns:
    print(f"Northbound pattern: {name}  (normal weekdays, 7 am - 7 pm)")
    con.sql(f"""
        SELECT
            CAST(st.stop_sequence AS INTEGER)   AS seq,
            s.stop_name,
            p.trains,
            p.median_min,
            p.pct_bunched,
            p.pct_big_gap,
            p.pct_irregular
        FROM read_csv('{GTFS}/stop_times.txt', {CSV}) st
        JOIN read_csv('{GTFS}/stops.txt', {CSV}) s USING (stop_id)
        LEFT JOIN platform_stats p USING (stop_id)
        WHERE st.trip_id = '{trip_id}'
        ORDER BY seq
    """).show(max_rows=40)
