# MBTA Transit Reliability

Continuous collection of Boston MBTA subway and light-rail vehicle positions, every 15 seconds, around the clock, turned into station-level arrivals, departures, dwell times and headways to measure how reliably the Red Line actually runs.

**Status, 16 December 2026:** 223,407 polls over 38 days (99.98% collection uptime, 4 failed polls, no gap longer than 90 seconds), about 15.5 million vehicle records, running at $0/month on Google Cloud's free tier.

## What the data shows

Red Line, 24 normal weekdays (9 November to 15 December 2026, excluding the 20 November diversion and Thanksgiving). A gap between trains counts as **irregular** if it is shorter than half, or longer than 1.5 times, the typical gap at that platform.

**1. Uneven service starts where the two branches merge.** Northbound, irregular gaps rise only gently along each branch, then roughly double at the first shared station:

| Northbound, 7 am to 7 pm | Irregular gaps | Gaps over 1.5× typical |
| --- | --- | --- |
| Braintree branch, Quincy Adams → JFK/UMass | 15% → 22% | 13–16% |
| Ashmont branch, Fields Corner → JFK/UMass | 15% → 17% | 13% |
| Andrew, first station after the junction | **39%** | **26%** |
| Trunk, South Station → Davis | 28–37% | 23–28% |

Each branch runs at roughly one train every 10 minutes. The shared track only gets evenly spaced trains if the two branches arrive at the junction half a cycle apart; when that timing slips, riders get two trains close together and then a long wait, and the long waits persist all the way to Alewife.

**2. What riders wait in the morning rush (7–9 am).** Downtown northbound, trains typically come every **4.3 minutes**, but 1 in 10 waits is longer than **9 minutes**, and about **1 in 4** gaps is over 1.5 times the typical gap. On the Braintree branch, the typical gap is about **9 minutes**, and 1 in 10 waits exceeds **17–18 minutes**.

**3. Bunching fades after the merge; long gaps don't.** Bunched pairs peak right after the junction (13% at Andrew, 10% at Broadway) and drop to 2–5% downtown, while long gaps stay at 23–28%. One plausible explanation, not yet tested: a train running too close behind another can be held, but a late train cannot be made early.

**4. A planned diversion, detected from train movements alone.** On a normal day, trains reverse almost only at Alewife, Ashmont and Braintree (0–8 mid-line reversals per day). On 20, 21 and 22 November there were **426, 322 and 306**, matching the MBTA's three-day suspension between Broadway and JFK/UMass and North Quincy. Downtown service on those days was less irregular (8–13%), but trains came about half as often, and the comparison is confounded: Broadway became a temporary terminal one stop south of downtown, where trains were re-spaced before turning back.

## How the numbers were checked

- **One train, traced by hand.** A single Red Line train was followed through 30 minutes of raw snapshots and its arrivals, dwells and turnaround worked out by eye. Every version of the pipeline must reproduce that reading exactly.
- **Two programs, one count.** DuckDB SQL and a separate Python script both counted 5,541,619 vehicle records in the first two weeks.
- **Trains are conserved.** Every train leaving one station reaches the next, so departures should match along the line. They do, within about 1%, including across the junction: the two branches' daytime departures at JFK/UMass (1,643 + 1,632 = 3,275) match Andrew's 3,279.

That last check caught a real error. The feed sometimes reports a train heading to the next stop and then back again. Counted naively, those glitches added about 950 phantom departures at Downtown Crossing over 24 weekdays and made downtown bunching look **4–5 times worse** than it is (18% instead of 4%). Other problems found and fixed along the way: departures timed across feed outages, turnarounds at temporary terminals counted as long dwells, UTC dates mixing two evenings into one "day", and a timetable file misread because of a quoted comma.

## Architecture

```mermaid
flowchart LR
    API["MBTA V3 API"] -->|every 15 s| C
    subgraph VM ["Google Cloud e2-micro, us-central1 (free tier)"]
        C["mbta-collector.service<br/>collect.py"] --> D[("data/raw/YYYY-MM-DD/HH.jsonl.gz")]
        H["mbta-heartbeat.timer<br/>heartbeat.py, every 5 min"] -->|reads newest record| D
        S["/etc/mbta/collector.env<br/>root-only secrets"] -.-> C
        S -.-> H
    end
    H -->|"OK, or /fail with reason"| HC["healthchecks.io"]
    HC -->|silence or failure| E["email alert"]
    D -->|rsync, incremental| B["laptop: backup + DuckDB analysis"]
    T["MBTA GTFS timetable"] --> B
    G["GitHub"] -->|git pull| VM
```

## Design decisions

**Collection**

- **Store raw, parse later.** Each API response is appended unmodified to an hourly gzipped JSON Lines file. Any parsing mistake can be fixed by re-running the parser; a mistake baked into stored data cannot.
- **Failures are data too.** A failed poll is written as a record with `"ok": false` and the error, so gaps in the dataset are explicit rather than silent.
- **Health means fresh data, not a live process.** The heartbeat reports healthy only if the last poll is under 5 minutes old, succeeded, and at least 2 GB of disk remains. Failures alert immediately; silence alerts after 15 minutes.
- **Least privilege.** The collector runs as a dedicated system user that can write its data folder but not modify its own code. Secrets live in a root-only file that systemd passes in.
- **Recovery is tested, not assumed.** Killed with `SIGKILL`, the collector was back in 11 seconds; after a reboot, it started on its own.
- **Free by design, verified on the bill.** e2-micro, 30 GB standard disk, us-central1, confirmed against actual billing.
- **Backups never shrink.** Off-cloud backups use `rsync` without `--delete`.

**Analysis**

- **Follow vehicles, not labels.** A train's label is its lead car, which changes when the train reverses.
- **A visit** is a run of snapshots where a train is at or heading to one stop in one direction. Arrival is the first `STOPPED_AT` snapshot; departure is the snapshot after the last one. With 15-second polling, each end is known to within 15 seconds.
- **Turnarounds from behaviour and the timetable.** Permanent terminals are where typical scheduled trips start and end; temporary ones (diversions) are where trains actually reverse. Neither counts as dwell.
- **Service days, not calendar days.** A day runs 3 am to 3 am Boston time, the way riders and the MBTA count it.
- **Exclude different plans, never bad days.** Diversions and holidays are analysed separately; days with poor service stay in, or the line would look more reliable than riders experienced.
- **Irregularity is relative to each platform's own typical gap**, so no schedule is assumed.

## Repository layout

| Path | Purpose |
| --- | --- |
| `collect.py` | Polls the API and appends each response to hourly `.jsonl.gz` files. |
| `heartbeat.py` | Checks freshness, success and disk space; reports to healthchecks.io. |
| `peek.py` | Summarises raw data: polls, failures, vehicle counts, gaps over 90 seconds. |
| `deploy/` | systemd units for the collector and heartbeat, and a template for the secrets file. |
| `analysis/stop_events.py` | Turns one service day of snapshots into stop events: arrival, departure, dwell, turnaround, terminal and boundary flags. |
| `analysis/run_all_days.py` | Builds every complete service day and prints a per-day summary, including mid-line turnarounds. |
| `analysis/headways.py` | Headways and bunching for one day. |
| `analysis/weekday_report.py` | Multi-day findings by day type: weekday rush hour and downtown comparison. |
| `analysis/irregularity_profile.py` | Irregularity at every northbound platform in travel order. |
| `analysis/duplicate_visits.py` | Data-quality check: repeated visits and train conservation. |
| `analysis/one_train.py`, `analysis/stop_names.py`, `analysis/check_counts.py` | Exploration and validation scripts. |

## Data format

One JSON object per line, one file per hour (UTC):

```
data/raw/2026-11-08/01.jsonl.gz
```

```json
{"fetched_at": "2026-11-08T01:31:09.821+00:00", "ok": true, "vehicles": [ ... ]}
```

`vehicles` holds the API's vehicle objects unchanged, including `current_status` (`STOPPED_AT`, `INCOMING_AT`, `IN_TRANSIT_TO`), stop, trip, route, direction and `updated_at`. Route types 0 and 1: Red, Orange, Blue, Green (B, C, D, E) and Mattapan. Growth is about 25 MB per day compressed.

## Running it

Collection, locally:

```
export MBTA_API_KEY=your-key
python3 collect.py
python3 peek.py
python3 heartbeat.py --dry-run
```

On a Debian server:

```
sudo git clone https://github.com/NavaneethMaruthi/mbta-transit-reliability.git /opt/mbta
sudo adduser --system --group --home /opt/mbta mbta
sudo mkdir -p /opt/mbta/data && sudo chown mbta:mbta /opt/mbta/data
sudo install -d /etc/mbta
sudo install -m 600 /opt/mbta/deploy/collector.env.example /etc/mbta/collector.env
sudo nano /etc/mbta/collector.env    # replace the placeholders with real values
sudo cp /opt/mbta/deploy/mbta-* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mbta-collector mbta-heartbeat.timer
```

Analysis (Python 3 with `duckdb`; raw data in `data/server/raw/`, GTFS unzipped in `data/gtfs/<date>/`):

```
python analysis/run_all_days.py
python analysis/weekday_report.py
python analysis/irregularity_profile.py
python analysis/duplicate_visits.py
```

## Limitations

- **15-second resolution.** Arrival and departure times are each known to within 15 seconds; differences in dwell smaller than that are not meaningful.
- **Red Line only, so far**, and one diversion: the diversion comparison rests on three days.
- **Relative thresholds.** "Irregular" compares each gap with that platform's typical gap, not with the published schedule.
- **Residual glitches.** About 1% of downtown visits still show feed back-and-forth, and more at Shawmut near the Ashmont terminal.
- **Holidays are labelled from the calendar** (26 and 27 November); diversions are detected from the data.

## Roadmap

- **Tested transformations:** move the pipeline into dbt, with train conservation as an automated test.
- **Orchestration:** schedule the daily build with Airflow.
- **On-time performance:** compare arrivals with the timetable version in force on each day.
- **Explanations:** collect MBTA service alerts alongside vehicle positions.
- **Other lines:** Orange, Blue and Green.

## Data source

Vehicle data comes from the MBTA V3 API; schedules from the MBTA GTFS feed. Use of the data is subject to the MBTA's terms for developers.