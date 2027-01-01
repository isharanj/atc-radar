-- analysis/queries.sql: every analysis query (FR-ANA-01), run by pipeline/analytics.py.
--
-- Each block starts with "-- name: <query>". Parameters, all named:
--   :airport  ICAO code
--   :since    unix seconds; only data after this moment counts
--   :offset   the airport's UTC offset in seconds
--   :cell     grid size in NM
--
-- Definitions used throughout, so that the tables agree with each other:
--   aircraft   airborne aircraft in one snapshot (kept_count - ground_count)
--   flight     ICAO address + callsign + local day, seen airborne
--   encounter  counted once, at its first_ts and at its closest point
--   local time ts + :offset, added before taking the hour or day (FR-ANA-03)

-- name: airports
-- Airports with data. Uses no parameters.
SELECT airport, COUNT(*) AS snapshots, MIN(ts) AS first_ts, MAX(ts) AS last_ts, MAX(synthetic) AS synthetic
FROM snapshots
GROUP BY airport
ORDER BY airport;

-- name: summary
SELECT COUNT(*) AS snapshots,
       COALESCE(SUM(synthetic), 0) AS synthetic_snapshots,
       MIN(ts) AS first_ts,
       MAX(ts) AS last_ts,
       COALESCE(SUM(kept_count), 0) AS positions,
       COALESCE(SUM(kept_count - ground_count), 0) AS airborne_positions,
       ROUND(AVG(kept_count - ground_count), 2) AS avg_aircraft
FROM snapshots
WHERE airport = :airport AND ts > :since;

-- name: peak_moment
-- The snapshot with most aircraft in the air; the earliest if several tie.
SELECT ts, kept_count - ground_count AS aircraft
FROM snapshots
WHERE airport = :airport AND ts > :since
ORDER BY aircraft DESC, ts
LIMIT 1;

-- name: flight_counts
SELECT COUNT(*) AS flights,
       COUNT(DISTINCT icao24) AS aircraft,
       COUNT(DISTINCT airline) AS airlines,
       COUNT(DISTINCT day) AS days
FROM (
  SELECT DISTINCT icao24, COALESCE(callsign, '') AS callsign, airline, CAST((ts + :offset) / 86400 AS INTEGER) AS day
  FROM positions
  WHERE airport = :airport AND ts > :since AND on_ground = 0
);

-- name: encounter_totals
SELECT COUNT(*) AS encounters,
       COALESCE(SUM(kind = 'LOS'), 0) AS los,
       COALESCE(SUM(kind = 'PREDICTED'), 0) AS predicted,
       ROUND(AVG(min_dist_nm), 2) AS avg_min_dist_nm
FROM encounters
WHERE airport = :airport AND first_ts > :since;

-- name: hourly
-- Local hour of day, always 24 rows. avg_aircraft is NULL where nothing was recorded.
WITH RECURSIVE hours(hour) AS (
  SELECT 0 UNION ALL SELECT hour + 1 FROM hours WHERE hour < 23
),
traffic AS (
  SELECT CAST((ts + :offset) / 3600 AS INTEGER) % 24 AS hour, COUNT(*) AS snapshots, AVG(kept_count - ground_count) AS avg_aircraft
  FROM snapshots
  WHERE airport = :airport AND ts > :since
  GROUP BY 1
),
conflicts AS (
  SELECT CAST((first_ts + :offset) / 3600 AS INTEGER) % 24 AS hour, COUNT(*) AS encounters, SUM(kind = 'LOS') AS los
  FROM encounters
  WHERE airport = :airport AND first_ts > :since
  GROUP BY 1
)
SELECT hours.hour,
       COALESCE(traffic.snapshots, 0) AS snapshots,
       ROUND(traffic.avg_aircraft, 2) AS avg_aircraft,
       COALESCE(conflicts.encounters, 0) AS encounters,
       COALESCE(conflicts.los, 0) AS los
FROM hours
LEFT JOIN traffic ON traffic.hour = hours.hour
LEFT JOIN conflicts ON conflicts.hour = hours.hour
ORDER BY hours.hour;

-- name: busiest_hours
-- The ten busiest single hours, each on its own date.
SELECT date(ts + :offset, 'unixepoch') AS day,
       CAST((ts + :offset) / 3600 AS INTEGER) % 24 AS hour,
       ROUND(AVG(kept_count - ground_count), 2) AS avg_aircraft,
       MAX(kept_count - ground_count) AS max_aircraft,
       COUNT(*) AS snapshots
FROM snapshots
WHERE airport = :airport AND ts > :since
GROUP BY 1, 2
ORDER BY AVG(kept_count - ground_count) DESC, 1, 2
LIMIT 10;

-- name: weekday_hour
-- Weekday 0 is Monday (1 Jan 1970 was a Thursday, hence + 3). Only hours with data.
SELECT (CAST((ts + :offset) / 86400 AS INTEGER) + 3) % 7 AS weekday,
       CAST((ts + :offset) / 3600 AS INTEGER) % 24 AS hour,
       ROUND(AVG(kept_count - ground_count), 2) AS avg_aircraft,
       COUNT(*) AS snapshots
FROM snapshots
WHERE airport = :airport AND ts > :since
GROUP BY 1, 2
ORDER BY 1, 2;

-- name: hotspots
-- Encounters per grid cell (FR-ANA-04). Cell 0 covers 0 <= x < :cell. CAST drops the
-- fraction, which rounds negative numbers up, so 1 is taken off those: a true floor.
SELECT (cell_x + 0.5) * :cell AS x_nm,
       (cell_y + 0.5) * :cell AS y_nm,
       COUNT(*) AS encounters,
       SUM(kind = 'LOS') AS los,
       ROUND(AVG(min_dist_nm), 2) AS avg_min_dist_nm,
       ROUND(MIN(alt_ft)) AS min_alt_ft,
       ROUND(MAX(alt_ft)) AS max_alt_ft
FROM (
  SELECT CAST(x_nm / :cell AS INTEGER) - (x_nm / :cell < CAST(x_nm / :cell AS INTEGER)) AS cell_x,
         CAST(y_nm / :cell AS INTEGER) - (y_nm / :cell < CAST(y_nm / :cell AS INTEGER)) AS cell_y,
         kind, min_dist_nm, alt_ft
  FROM encounters
  WHERE airport = :airport AND first_ts > :since
)
GROUP BY cell_x, cell_y
ORDER BY encounters DESC, los DESC, cell_x, cell_y;

-- name: density
-- Airborne positions per cell of the same grid.
SELECT (cell_x + 0.5) * :cell AS x_nm, (cell_y + 0.5) * :cell AS y_nm, COUNT(*) AS positions
FROM (
  SELECT CAST(x_nm / :cell AS INTEGER) - (x_nm / :cell < CAST(x_nm / :cell AS INTEGER)) AS cell_x,
         CAST(y_nm / :cell AS INTEGER) - (y_nm / :cell < CAST(y_nm / :cell AS INTEGER)) AS cell_y
  FROM positions
  WHERE airport = :airport AND ts > :since AND on_ground = 0
)
GROUP BY cell_x, cell_y
ORDER BY cell_x, cell_y;

-- name: altitude_bands
-- Each band's share of airborne positions beside its share of encounters, in percent.
-- risk is encounter share / traffic share: above 1, more conflicts than its traffic explains.
WITH bands(band_no, band) AS (
  VALUES (0, 'Below FL100'), (1, 'FL100-200'), (2, 'FL200-300'), (3, 'FL300+')
),
traffic AS (
  SELECT CASE WHEN alt_ft < 10000 THEN 0 WHEN alt_ft < 20000 THEN 1 WHEN alt_ft < 30000 THEN 2 ELSE 3 END AS band_no, COUNT(*) AS n
  FROM positions
  WHERE airport = :airport AND ts > :since AND on_ground = 0 AND alt_ft IS NOT NULL
  GROUP BY 1
),
conflicts AS (
  SELECT CASE WHEN alt_ft < 10000 THEN 0 WHEN alt_ft < 20000 THEN 1 WHEN alt_ft < 30000 THEN 2 ELSE 3 END AS band_no, COUNT(*) AS n
  FROM encounters
  WHERE airport = :airport AND first_ts > :since
  GROUP BY 1
),
shares AS (
  SELECT band_no, band, COALESCE(traffic.n, 0) AS positions, COALESCE(conflicts.n, 0) AS encounters,
         100.0 * COALESCE(traffic.n, 0) / SUM(traffic.n) OVER () AS traffic_share,
         100.0 * COALESCE(conflicts.n, 0) / SUM(conflicts.n) OVER () AS encounter_share
  FROM bands
  LEFT JOIN traffic USING (band_no)
  LEFT JOIN conflicts USING (band_no)
)
SELECT band, positions, encounters, ROUND(traffic_share, 2) AS traffic_share, ROUND(encounter_share, 2) AS encounter_share,
       ROUND(encounter_share / NULLIF(traffic_share, 0), 2) AS risk
FROM shares
ORDER BY band_no;

-- name: airlines
-- Top 10 by flights. An encounter between two aircraft of one airline counts once for it.
WITH flown AS (
  SELECT airline, COUNT(*) AS flights
  FROM (
    SELECT DISTINCT airline, icao24, callsign, CAST((ts + :offset) / 86400 AS INTEGER) AS day
    FROM positions
    WHERE airport = :airport AND ts > :since AND on_ground = 0 AND airline IS NOT NULL
  )
  GROUP BY airline
),
involved AS (
  SELECT airline, COUNT(*) AS encounters
  FROM (
    SELECT id, substr(cs1, 1, 3) AS airline FROM encounters
    WHERE airport = :airport AND first_ts > :since AND cs1 GLOB '[A-Z][A-Z][A-Z][0-9]*'
    UNION
    SELECT id, substr(cs2, 1, 3) FROM encounters
    WHERE airport = :airport AND first_ts > :since AND cs2 GLOB '[A-Z][A-Z][A-Z][0-9]*'
  )
  GROUP BY airline
)
SELECT airline, flights, COALESCE(encounters, 0) AS encounters,
       ROUND(1000.0 * COALESCE(encounters, 0) / flights, 1) AS per_1000_flights
FROM flown
LEFT JOIN involved USING (airline)
ORDER BY flights DESC, airline
LIMIT 10;

-- name: recent_encounters
SELECT first_ts, last_ts, cs1, cs2, ac1, ac2, kind, ROUND(min_dist_nm, 2) AS min_dist_nm, ROUND(dalt_ft) AS dalt_ft,
       ROUND(alt_ft) AS alt_ft, ROUND(x_nm, 1) AS x_nm, ROUND(y_nm, 1) AS y_nm, synthetic
FROM encounters
WHERE airport = :airport AND first_ts > :since
ORDER BY first_ts DESC, id DESC
LIMIT 20;

-- name: data_quality
-- One row per local day. raw_count = kept_count + every dropped_* column.
SELECT date(ts + :offset, 'unixepoch') AS day,
       COUNT(*) AS snapshots,
       SUM(raw_count) AS raw_count,
       SUM(kept_count) AS kept_count,
       ROUND(100.0 * SUM(kept_count) / NULLIF(SUM(raw_count), 0), 1) AS kept_pct,
       SUM(dropped_no_pos) AS dropped_no_pos,
       SUM(dropped_stale) AS dropped_stale,
       SUM(dropped_invalid) AS dropped_invalid,
       SUM(dropped_dup) AS dropped_dup,
       SUM(dropped_range) AS dropped_range,
       ROUND(AVG(latency_ms)) AS avg_latency_ms,
       MAX(synthetic) AS synthetic
FROM snapshots
WHERE airport = :airport AND ts > :since
GROUP BY 1
ORDER BY 1 DESC;
