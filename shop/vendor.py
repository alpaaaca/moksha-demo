"""A stand-in for the payment provider: makes settlement exports, then calls back.

    python -m shop.vendor [--server URL] [--delay 10] [--silent]   (or: make vendor)

It watches data/shop/vendor/jobs/ for requests (request_settlement writes
them), takes `delay` seconds over each, writes the export to
data/shop/vendor/exports/, and signals the run named in the request.

It isn't moksha code and doesn't import moksha: the callback is a plain
HTTP POST to the server's API, which is all a real provider's webhook (or
a small service relaying it) would need:

    POST {server}/moksha.v1.RunService/SignalRun
    {"runId": "<run>", "name": "settlement_ready",
     "payloadJson": "{\"job\": ..., \"status\": \"succeeded\", \"location\": ...}"}

--silent makes the export and never calls back, to watch a run time out.
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "shop"
JOBS = DATA / "vendor" / "jobs"
EXPORTS = DATA / "vendor" / "exports"
DONE = JOBS / "done"
REGIONS = ("eu", "us", "apac", "latam")
FEE_RATE, FEE_FIXED = Decimal("0.014"), Decimal("0.25")  # 1.4% + 0.25 a payment
CENTS = Decimal("0.01")


def export(day: str) -> list[dict]:
    """The day's settlement: per region and currency, what was paid, the
    provider's fees and what it pays out. Orders without a currency it
    couldn't charge, so they aren't in it."""
    acc: dict[tuple[str, str], list] = defaultdict(lambda: [0, Decimal(0)])
    for region in REGIONS:
        f = DATA / "orders" / region / f"{day}.jsonl"
        if not f.is_file():
            continue
        for line in f.read_text().splitlines():
            o = json.loads(line)
            if not o.get("currency"):
                continue
            a = acc[(region, o["currency"])]
            a[0] += 1
            a[1] += sum(Decimal(str(x["unit_price"])) * x["qty"] for x in o["lines"])
    rows = []
    for (region, currency), (n, gross) in sorted(acc.items()):
        fees = (gross * FEE_RATE + FEE_FIXED * n).quantize(CENTS)
        rows.append({"region": region, "currency": currency, "payments": n, "gross": str(gross.quantize(CENTS)),
                     "fees": str(fees), "net": str((gross - fees).quantize(CENTS))})
    return rows


def signal(server: str, run: str, name: str, payload: dict) -> None:
    body = {"runId": run, "name": name, "payloadJson": json.dumps(payload)}
    req = urllib.request.Request(f"{server}/moksha.v1.RunService/SignalRun", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            print(f"  signalled {name!r} to run {run}: {json.loads(resp.read()).get('signalId')}")
    except urllib.error.HTTPError as e:
        # e.g. the run finished (timed out) before the export was ready
        print(f"  run {run} didn't take the signal: {e.code} {e.read().decode(errors='replace')}")


def handle(job_file: Path, server: str, delay: float, silent: bool) -> None:
    req = json.loads(job_file.read_text())
    job, day, cb = req["job"], req["day"], req["callback"]
    print(f"{job}: working on {day}'s settlement ({delay:g}s)")
    time.sleep(delay)
    DONE.mkdir(parents=True, exist_ok=True)
    if job_file.with_suffix(".cancel").exists():
        print(f"{job}: cancelled by the shop, dropped")
        job_file.with_suffix(".cancel").rename(DONE / f"{job}.cancel")
        job_file.rename(DONE / job_file.name)
        return
    rows = export(day)
    if rows:
        EXPORTS.mkdir(parents=True, exist_ok=True)
        out = EXPORTS / f"{job}.csv"
        with out.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        payload = {"job": job, "status": "succeeded", "location": str(out), "rows": len(rows)}
        print(f"{job}: export ready, {len(rows)} rows: {out}")
    else:
        payload = {"job": job, "status": "failed", "error": f"no payments on {day}"}
        print(f"{job}: failed, no payments on {day}")
    job_file.rename(DONE / job_file.name)
    if silent:
        print(f"  --silent: not calling back run {cb['run']}")
        return
    signal(server, cb["run"], cb["signal"], payload)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--server", default=os.environ.get("MOKSHA_SERVER", "http://127.0.0.1:7070"))
    p.add_argument("--delay", type=float, default=10, help="seconds a job takes (default 10)")
    p.add_argument("--silent", action="store_true", help="never call back")
    p.add_argument("--once", action="store_true", help="handle the jobs waiting now, then exit")
    args = p.parse_args(argv)
    JOBS.mkdir(parents=True, exist_ok=True)
    print(f"provider: watching {JOBS}, calling back {args.server}" + (" (silent)" if args.silent else ""))
    while True:
        for f in sorted(JOBS.glob("*.json")):
            handle(f, args.server, args.delay, args.silent)
        for c in JOBS.glob("*.cancel"):  # cancelled after it was done: too late, set it aside
            if (DONE / c.with_suffix(".json").name).exists():
                print(f"{c.stem}: cancelled after it was done, nothing to stop")
                c.rename(DONE / c.name)
        if args.once:
            return
        time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
