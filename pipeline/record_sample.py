"""pipeline/record_sample.py: makes the recorded sample of live traffic (FR-LIV-12).

  python -m pipeline.record_sample               record 30 minutes of EGLL, then write the file
  python -m pipeline.record_sample --build-only  write the file again from the saved replies

It asks adsb.lol every 8 s and keeps each reply in data/recording/, which is git-ignored.
From these it writes web/data/recorded-egll.json.gz, which the radar replays when no live
source answers. The source is adsb.lol because its licence (ODbL) allows publishing data
with a credit; the credit is in the file. adsb.fi's terms do not clearly allow it.

File format: see SRS 11.4.
"""

import argparse
import gzip
import json
import time

from pipeline import config, feeds

S = config.SAMPLE


def record(minutes):
    """Save one reply per interval. A failed request leaves a gap, which the replay bridges."""
    folder = config.SAMPLE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.json.gz"):
        old.unlink()
    airport = config.AIRPORTS[S["airport"]]
    url = feeds.adsblol_url(airport["lat"], airport["lon"], S["radius_nm"])
    count = round(minutes * 60 / S["interval_s"])
    started = time.monotonic()
    for i in range(count):
        time.sleep(max(0, started + i * S["interval_s"] - time.monotonic()))
        try:
            body = feeds.request_json(url, timeout=S["interval_s"] - 1)
        except feeds.FeedError as err:
            print(f"{i + 1}/{count} failed: {err}", flush=True)
            continue
        (folder / f"{i:04}.json.gz").write_bytes(gzip.compress(body))
        if i % 15 == 0:
            print(f"{i + 1}/{count}", flush=True)


CREDIT = "Contains information from adsb.lol (https://adsb.lol), made available under the Open Database License (https://opendatacommons.org/licenses/odbl/1-0/)."


def build(folder=config.SAMPLE_DIR, target=config.SAMPLE_FILE):
    """Write the sample from the saved replies. Returns its content."""
    payloads = [json.loads(gzip.decompress(path.read_bytes())) for path in sorted(folder.glob("*.json.gz"))]
    if not payloads:
        raise SystemExit(f"No saved replies in {folder}. Record first.")
    tracks = {}  # ICAO address -> {"cs", "type", "reports": [(t, lat, lon, alt, gs, hdg, vs, ground), ...]}
    start = end = None
    for payload in payloads:
        ts, records = feeds.parse_adsblol(payload)
        start, end = start or ts, ts
        for item, r in zip(payload["ac"], records):
            add_report(tracks, item, r, ts - start)
    aircraft = [
        {"id": key, "cs": track["cs"] or key.upper(), "type": track["type"], **encode(track["reports"])}
        for key, track in sorted(tracks.items()) if len(track["reports"]) > 1
    ]
    sample = {
        "airport": S["airport"], "start": round(start), "duration_s": round(end - start),
        "source": "adsb.lol", "licence": "ODbL-1.0", "credit": CREDIT, "aircraft": aircraft,
    }
    body = json.dumps(sample, separators=(",", ":")).encode()
    target.write_bytes(gzip.compress(body, 9, mtime=0))  # no time inside, so the same replies give the same file
    return sample


def add_report(tracks, item, r, seconds):
    """Add one record, if it has a position newer than the last one of that aircraft."""
    if not r["icao24"] or None in (r["lat"], r["lon"], r["alt_ft"]) or (r["age_s"] or 0) > config.SAMPLE_GAP_S:
        return
    track = tracks.setdefault(r["icao24"], {"cs": "", "type": "", "reports": []})
    track["cs"] = r["callsign"] or track["cs"] or feeds.text(item.get("r"))
    track["type"] = r["type"] or track["type"]
    t = round((seconds - (r["age_s"] or 0)) * 10)
    last = track["reports"][-1] if track["reports"] else None
    if last and t <= last[0]:
        return
    heading = r["track"] if r["track"] is not None else last[5] if last else 0
    track["reports"].append((
        t, round(r["lat"] * 10_000), round(r["lon"] * 10_000), round(r["alt_ft"]), round(r["gs_kt"] or 0),
        round(heading) % 360, round(r["vs_fpm"] or 0), int(r["on_ground"]),
    ))


def encode(reports):
    """Columns of differences. They are small numbers that repeat, which compress well."""
    names = ("t", "lat", "lon", "alt", "gs", "hdg", "vs", "ground")
    return {name: [b - a for a, b in zip((0, *column), column)] for name, column in zip(names, zip(*reports))}


def main():
    parser = argparse.ArgumentParser(description="Record the sample of live traffic")
    parser.add_argument("--minutes", type=float, default=S["minutes"])
    parser.add_argument("--build-only", action="store_true", help="use the replies saved last time")
    args = parser.parse_args()
    if not args.build_only:
        record(args.minutes)
    sample = build()
    print(f"{config.SAMPLE_FILE}: {len(sample['aircraft'])} aircraft, {sample['duration_s'] / 60:.1f} min, {config.SAMPLE_FILE.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
