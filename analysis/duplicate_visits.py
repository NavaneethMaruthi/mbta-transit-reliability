"""
Diagnose duplicate visits: one train producing two departures at the same
platform, which creates fake short headways.

Two suspects, both from rules in stop_events.py:
  - gap split: the same train has two CONSECUTIVE visits at the same stop.
    Same stop and same direction can only be split by the 60-second gap
    rule, so the feed lost the train for over a minute.
  - flicker:   the stop goes X -> Y -> X. The feed briefly pointed at the
    next stop, then back, so X counts twice.

Also prints departures per northbound trunk platform: the same trains pass
every station, so the counts should be nearly equal ("trains are conserved").

Normal weekdays only, matching irregularity_profile.py.

Usage, from the project folder:
    python analysis/duplicate_visits.py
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

con.sql(f"CREATE TABLE stops AS SELECT * FROM read_csv('{GTFS}/stops.txt', {CSV})")

con.sql("""
CREATE TABLE sequenced AS
SELECT
    e.*,
    lag(e.stop_id)       OVER w AS prev1_stop,
    lag(e.stop_id, 2)    OVER w AS prev2_stop,
    lag(e.departure_ts)  OVER w AS prev1_departure
FROM ev e
WHERE e.day IN (SELECT day FROM weekdays)
WINDOW w AS (PARTITION BY e.day, e.vehicle_id ORDER BY e.arrival_ts, e.departure_ts)
""")

print("Northbound platforms with the most repeated visits (normal weekdays):")
con.sql("""
SELECT
    s.stop_name,
    count(*)                                                   AS visits,
    count(*) FILTER (WHERE q.stop_id = q.prev1_stop)           AS gap_splits,
    count(*) FILTER (WHERE q.stop_id <> q.prev1_stop
                       AND q.stop_id = q.prev2_stop)           AS flickers,
    median(date_diff('second', q.prev1_departure, q.arrival_ts))
        FILTER (WHERE q.stop_id = q.prev1_stop)                AS median_split_gap_s
FROM sequenced q
JOIN stops s USING (stop_id)
WHERE q.direction = 1
  AND NOT q.is_terminal_station
GROUP BY s.stop_name
ORDER BY gap_splits + flickers DESC
LIMIT 15
""").show()

print("Departures per northbound trunk platform (should be nearly equal):")
con.sql("""
SELECT
    s.stop_name,
    count(*)                                                   AS departures,
    count(*) FILTER (WHERE q.stop_id = q.prev1_stop
                        OR (q.stop_id <> q.prev1_stop
                            AND q.stop_id = q.prev2_stop))     AS repeats,
    count(*) - count(*) FILTER (WHERE q.stop_id = q.prev1_stop
                        OR (q.stop_id <> q.prev1_stop
                            AND q.stop_id = q.prev2_stop))     AS without_repeats
FROM sequenced q
JOIN stops s USING (stop_id)
WHERE q.direction = 1
  AND q.kind IN ('stopped', 'passed')
  AND NOT q.is_turnaround
  AND q.departure_ts IS NOT NULL
  AND s.stop_name IN ('Andrew', 'Broadway', 'South Station',
                      'Downtown Crossing', 'Park Street', 'Charles/MGH',
                      'Kendall/MIT', 'Central', 'Harvard', 'Porter', 'Davis')
GROUP BY s.stop_name
ORDER BY min(CASE s.stop_name
    WHEN 'Andrew' THEN 1 WHEN 'Broadway' THEN 2 WHEN 'South Station' THEN 3
    WHEN 'Downtown Crossing' THEN 4 WHEN 'Park Street' THEN 5
    WHEN 'Charles/MGH' THEN 6 WHEN 'Kendall/MIT' THEN 7 WHEN 'Central' THEN 8
    WHEN 'Harvard' THEN 9 WHEN 'Porter' THEN 10 WHEN 'Davis' THEN 11 END)
""").show()
