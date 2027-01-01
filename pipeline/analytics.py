"""pipeline/analytics.py: runs analysis/queries.sql and explains the results.

build_report() runs every query for one airport, period and grid size, and adds
findings in plain language. The dashboard gets it from server.py; here it is a
command:

  python -m pipeline.analytics --airport VIDP [--days 7] [--cell 5] [--csv DIR] [--json FILE]

A report is {airport, period, cell_nm, synthetic, data_label, findings, tables},
where tables holds each query's rows as a list of dicts, by query name.
"""

import argparse
import csv
import io
import json
import math
import re
import sys
from contextlib import closing
from pathlib import Path

from pipeline import config, db

COMPASS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")


# --- Running the queries (FR-ANA-01) ----------------------------------------------


def load_queries():
    """{name: SQL} from analysis/queries.sql."""
    blocks = re.split(r"^-- name: *(\w+) *$", config.QUERIES_FILE.read_text(encoding="utf-8"), flags=re.MULTILINE)
    return dict(zip(blocks[1::2], blocks[2::2]))


QUERIES = load_queries()
REPORT_TABLES = tuple(name for name in QUERIES if name != "airports")


def run_query(conn, name, **params):
    return [dict(row) for row in conn.execute(QUERIES[name], params)]


def airports_with_data(conn):
    """Rows for GET /api/analytics/airports (SRS 10.2)."""
    return [
        {
            "code": r["airport"], "name": config.AIRPORTS[r["airport"]]["name"], "snapshots": r["snapshots"],
            "first_ts": r["first_ts"], "last_ts": r["last_ts"], "synthetic": bool(r["synthetic"]),
        }
        for r in run_query(conn, "airports")
        if r["airport"] in config.AIRPORTS
    ]


def build_report(conn, code, days=config.REPORT_DAYS, cell=config.REPORT_CELL_NM):
    """Every query and the findings. days = 0 means all data."""
    airport = config.AIRPORTS[code]
    conn.execute("BEGIN")  # one view of the database, so the tables agree while the collector writes
    try:
        last_ts = next((a["last_ts"] for a in airports_with_data(conn) if a["code"] == code), None)
        # FR-ANA-03: back from the latest data, not from now.
        since = last_ts - days * 86_400 if days and last_ts is not None else 0
        params = {"airport": code, "since": since, "offset": airport["utc_offset_s"], "cell": cell}
        tables = {name: run_query(conn, name, **params) for name in REPORT_TABLES}
    finally:
        conn.rollback()
    for table in ("hotspots", "recent_encounters"):
        for row in tables[table]:
            row.update(from_airport(row["x_nm"], row["y_nm"]))
    summary = tables["summary"][0]
    label = data_label(summary)
    return {
        "airport": {"code": code, **airport},
        "period": {"days": days, "first_ts": summary["first_ts"], "last_ts": summary["last_ts"]},
        "cell_nm": cell,
        "synthetic": summary["synthetic_snapshots"] > 0,
        "data_label": label,
        "findings": find(airport["name"], tables),
        "tables": tables,
    }


def data_label(summary):
    """FR-ANA-08."""
    if not summary["synthetic_snapshots"]:
        return "recorded traffic" if summary["snapshots"] else "no data"
    return config.SYNTHETIC_LABEL if summary["synthetic_snapshots"] == summary["snapshots"] else "includes " + config.SYNTHETIC_LABEL


def from_airport(x, y):
    """FR-ANA-04: distance (NM) and bearing (degrees) from the airport."""
    return {"distance_nm": round(math.hypot(x, y), 1), "bearing_deg": round(math.degrees(math.atan2(x, y))) % 360}


def compass(bearing):
    return COMPASS[round(bearing / 45) % 8]


# --- Findings (FR-ANA-05) -----------------------------------------------------------


def find(place, tables):
    """Findings read from the tables. An entry is None when the data cannot support it."""
    hourly = tables["hourly"]
    recorded = [h for h in hourly if h["avg_aircraft"] is not None]
    hotspots = tables["hotspots"]
    encounters = tables["encounter_totals"][0]["encounters"]
    flights = tables["flight_counts"][0]["flights"]
    bands = [b for b in tables["altitude_bands"] if b["risk"]]

    found = dict.fromkeys(("busiest_hour", "quietest_hour", "conflict_peak_hour", "top_hotspot", "top3_share_pct", "riskiest_band", "per_1000_flights"))
    if recorded:
        found["busiest_hour"] = pick(max(recorded, key=lambda h: h["avg_aircraft"]), "hour", "avg_aircraft")
    if len(recorded) > 1:
        found["quietest_hour"] = pick(min(recorded, key=lambda h: h["avg_aircraft"]), "hour", "avg_aircraft")
    if flights:
        found["per_1000_flights"] = round(1000 * encounters / flights, 1)
    if encounters:
        found["conflict_peak_hour"] = pick(max(hourly, key=lambda h: h["encounters"]), "hour", "encounters")
        top = hotspots[0]
        found["top_hotspot"] = {
            **pick(top, "x_nm", "y_nm", "distance_nm", "bearing_deg", "encounters"),
            "direction": compass(top["bearing_deg"]), "share_pct": percent(top["encounters"], encounters),
        }
        found["top3_share_pct"] = percent(sum(h["encounters"] for h in hotspots[:3]), encounters)
    if bands:
        found["riskiest_band"] = pick(max(bands, key=lambda b: b["risk"]), "band", "risk", "traffic_share", "encounter_share")
    return {**found, "headline": headline(place, found), "sentences": sentences(found)}


def pick(row, *names):
    return {name: row[name] for name in names}


def percent(part, whole):
    return round(100 * part / whole, 1)


def clock(hour):
    return f"{hour:02d}:00"


def headline(place, f):
    if not f["busiest_hour"]:
        return f"No traffic has been recorded for {place} yet."
    hour, aircraft = clock(f["busiest_hour"]["hour"]), f"{f['busiest_hour']['avg_aircraft']:.0f} aircraft airborne on average"
    if f["quietest_hour"]:
        text = f"{place} is busiest in the hour from {hour}, with {aircraft}"
    else:  # nothing to compare it with
        text = f"{place} has been recorded only in the hour from {hour} so far, with {aircraft}"
    if not f["top_hotspot"]:
        return text + "; no conflicts were recorded."
    spot = f["top_hotspot"]
    return f"{text}; {spot['share_pct']:.0f}% of conflicts happen in one cell {spot['distance_nm']:.0f} NM {spot['direction']} of the airport."


def sentences(f):
    """The findings that the headline leaves out or needs explained."""
    lines = []
    if f["quietest_hour"]:
        lines.append(f"Traffic is lightest from {clock(f['quietest_hour']['hour'])}, with {f['quietest_hour']['avg_aircraft']:.1f} aircraft on average.")
    if f["conflict_peak_hour"]:
        lines.append(f"Most conflicts start in the hour from {clock(f['conflict_peak_hour']['hour'])} ({f['conflict_peak_hour']['encounters']}).")
        lines.append(f"The three busiest hotspot cells hold {f['top3_share_pct']:.0f}% of all encounters.")
    if f["riskiest_band"]:
        band = f["riskiest_band"]
        lines.append(
            f"{band['band']} is the riskiest altitude band: {band['encounter_share']:.0f}% of encounters "
            f"from {band['traffic_share']:.0f}% of traffic ({band['risk']:.1f} times its share)."
        )
    if f["per_1000_flights"] is not None:
        lines.append(f"There were {f['per_1000_flights']:.1f} encounters per 1,000 flights.")
    return lines


# --- Export (FR-ANA-07) ----------------------------------------------------------------


def to_csv(rows):
    """A table as CSV text. Spreadsheets run cells starting with = + - or @ as formulas,
    and callsigns come from outside, so such text gets a leading apostrophe."""
    out = io.StringIO()
    if rows:
        writer = csv.DictWriter(out, rows[0], lineterminator="\r\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "'" + v if isinstance(v, str) and v[:1] in tuple("=+-@") else v for k, v in row.items()})
    return out.getvalue()


def csv_name(report, table):
    """e.g. VIDP-hotspots-synthetic-demo-data.csv, so the label stays with the file (FR-ANA-08)."""
    label = "-" + config.SYNTHETIC_LABEL.replace(" ", "-") if report["synthetic"] else ""
    return f"{report['airport']['code']}-{table}{label}.csv"


def to_text(report):
    """The command-line report."""
    tables, findings = report["tables"], report["findings"]
    days = report["period"]["days"]
    lines = [
        f"{report['airport']['code']} {report['airport']['name']}, {f'last {days} days of data' if days else 'all data'} ({report['data_label']})",
        "", findings["headline"], *(f"- {s}" for s in findings["sentences"]),
    ]
    for title, name, columns in [
        ("Top hotspots", "hotspots", ("distance_nm", "bearing_deg", "encounters", "los", "avg_min_dist_nm", "min_alt_ft", "max_alt_ft")),
        ("Altitude bands", "altitude_bands", ("band", "traffic_share", "encounter_share", "risk")),
        ("By local hour", "hourly", ("hour", "avg_aircraft", "encounters", "los")),
        ("Airlines", "airlines", ("airline", "flights", "encounters", "per_1000_flights")),
        ("Data quality", "data_quality", ("day", "snapshots", "raw_count", "kept_count", "kept_pct")),
    ]:
        rows = tables[name][:5] if name == "hotspots" else tables[name]
        cells = [columns, *([("-" if r[c] is None else str(r[c])) for c in columns] for r in rows)]
        widths = [max(len(row[i]) for row in cells) for i in range(len(columns))]
        lines += ["", title, *("  ".join(c.rjust(w) for c, w in zip(row, widths)) for row in cells)]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Report on recorded traffic")
    parser.add_argument("--airport", required=True, type=str.upper, choices=config.AIRPORTS)
    parser.add_argument("--days", type=int, default=config.REPORT_DAYS, help="days back from the latest data; 0 for all")
    parser.add_argument("--cell", type=int, default=config.REPORT_CELL_NM, choices=config.REPORT_CELLS_NM, help="grid size in NM")
    parser.add_argument("--csv", type=Path, metavar="DIR", help="also write every table as a CSV file")
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write the whole report")
    args = parser.parse_args()
    if not 0 <= args.days <= config.REPORT_DAYS_MAX:
        parser.error(f"--days must be 0 to {config.REPORT_DAYS_MAX}")
    with closing(db.connect()) as conn:
        report = build_report(conn, args.airport, args.days, args.cell)
    print(to_text(report))
    if args.csv:
        args.csv.mkdir(parents=True, exist_ok=True)
        for name, rows in report["tables"].items():
            (args.csv / csv_name(report, name)).write_text(to_csv(rows), encoding="utf-8", newline="")
        print(f"\nWrote {len(report['tables'])} CSV files to {args.csv}", file=sys.stderr)
    if args.json:
        args.json.write_text(json.dumps(report, separators=(",", ":")), encoding="utf-8")
        print(f"\nWrote {args.json}", file=sys.stderr)


if __name__ == "__main__":
    main()
