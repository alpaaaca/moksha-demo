"""The shop's steps. Each is plain Python: callable as is in tests.

Which steps say what about reuse, and why:

- The extracts (load_catalog, extract_region, fx_rates, poll_returns) read
  sources moksha can't fingerprint (files, an API), so they run every time:
  reuse=False, or reuse="6h" for the FX API, whose past rates don't move.
- Everything after them reads only its inputs and arguments: reuse=True.
  When an extract comes out byte-identical, all of it is reused.
"""

import csv
import html
import json
import logging
import os
import random
import statistics
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import moksha as mk

from . import datasets

DATA = Path(__file__).resolve().parent.parent / "data" / "shop"
REGIONS = ("eu", "us", "apac", "latam")
CENTS = Decimal("0.01")
log = logging.getLogger(__name__)


def shard(day: str, region: str) -> str:
    """One region's slice of one day, as a partition: "2026-10-17.apac"."""
    return f"{day}.{region}"


def split(shard_: str) -> tuple[str, str]:
    day, _, region = shard_.rpartition(".")
    return day, region


# --- extracts: they read the outside world -----------------------------------


@mk.step(reuse=False, output=datasets.products)
def load_catalog() -> dict:
    """The product catalog (sku, name, category, cost)."""
    src = DATA / "products.csv"
    text = src.read_text()
    (mk.output().path / "products.csv").write_text(text)
    n = len(text.splitlines()) - 1
    print(f"{n} products")
    return {"products": n}


class SourceLate(Exception):
    """A region's file isn't there (yet): worth retrying."""


@mk.step(reuse=False, output=datasets.orders)
def extract_region(shard: str) -> dict:
    """One region's orders for one day, as delivered (not checked yet)."""
    day, region = split(shard)
    src = DATA / "orders" / region / f"{day}.jsonl"
    if not src.exists():
        # Retried (the shop's defaults): a late file often arrives within minutes.
        raise SourceLate(f"{region} hasn't delivered {src.name} yet")
    text = src.read_text()
    (mk.output().path / "orders.jsonl").write_text(text)
    n = text.count("\n")
    mk.output().stats["lines"] = n
    print(f"{region}: {n} orders for {day}")
    return {"region": region, "lines": n}


# Its own retries and timeout, over the shop's: the API fails often but fast.
@mk.step(reuse="6h", output=datasets.fx, retry=mk.Retry(limit=6, backoff="exponential", initial=0.5, max=8),
         timeout=30)
def fx_rates(day: str) -> dict:
    """The day's exchange rates, from a (simulated, flaky) rates API.

    It fails about one call in three (FX_FAILURE_RATE): watch the
    attempts and their backoff on the step's page in the web UI.
    """
    if random.random() < float(os.environ.get("FX_FAILURE_RATE", "0.3")):
        raise ConnectionError("rates API: 503 Service Unavailable")
    rates = {"EUR": "1"}
    with (DATA / "fx.csv").open() as f:
        for r in csv.DictReader(f):
            if r["day"] == day:
                rates[r["currency"]] = r["per_eur"]
    if len(rates) == 1:
        # A day the API has no rates for will never have them: don't retry.
        raise mk.NonRetryable(f"rates API has no rates for {day}")
    (mk.output().path / "rates.json").write_text(json.dumps(rates, sort_keys=True, indent=1))
    print("1 EUR = " + ", ".join(f"{v} {k}" for k, v in sorted(rates.items()) if k != "EUR"))
    return rates


# --- transforms: reused while their inputs don't change ----------------------


@mk.step(reuse=True, output=datasets.clean_orders, queue="compute")
def clean_region(orders: mk.DataVersion, fx: mk.DataVersion, catalog: mk.DataVersion, shard: str) -> dict:
    """Checks each order, converts it to EUR and prices its cost.

    Writes the good lines to lines.csv and the bad orders, with why, to
    rejects.jsonl; returns the region's totals (small: they go in the
    run's history and on to daily_summary).
    """
    day, region = split(shard)
    rates = json.loads(fx.path("rates.json").read_text())
    with catalog.path("products.csv").open() as f:
        products = {r["sku"]: r for r in csv.DictReader(f)}

    out = mk.output()
    good, rejects = [], []
    for raw in orders.path("orders.jsonl").read_text().splitlines():
        o = json.loads(raw)
        why = _invalid(o, products, rates)
        if why:
            rejects.append({"order_id": o.get("order_id"), "why": why, "order": o})
            continue
        per_eur = Decimal(rates[o["currency"]])
        for line in o["lines"]:
            p = products[line["sku"]]
            revenue = (Decimal(str(line["unit_price"])) * line["qty"] / per_eur).quantize(CENTS)
            cost = (Decimal(p["unit_cost_eur"]) * line["qty"]).quantize(CENTS)
            good.append({"order_id": o["order_id"], "customer": o["customer"], "sku": line["sku"],
                         "category": p["category"], "qty": line["qty"], "revenue_eur": revenue, "cost_eur": cost})

    with (out.path / "lines.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["order_id", "customer", "sku", "category", "qty", "revenue_eur", "cost_eur"])
        w.writeheader()
        w.writerows(good)
    (out.path / "rejects.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rejects))

    revenue = sum((g["revenue_eur"] for g in good), Decimal(0))
    cost = sum((g["cost_eur"] for g in good), Decimal(0))
    by_category: dict[str, Decimal] = defaultdict(Decimal)
    by_customer: dict[str, Decimal] = defaultdict(Decimal)
    for g in good:
        by_category[g["category"]] += g["revenue_eur"]
        by_customer[g["customer"]] += g["revenue_eur"]
    orders_ok = len({g["order_id"] for g in good})
    out.stats.update(lines=len(good), rejected=len(rejects))
    if rejects:
        reasons = Counter(r["why"] for r in rejects)
        log.warning("%s: rejected %d of %d orders: %s", shard, len(rejects), orders_ok + len(rejects),
                    ", ".join(f"{n}× {why}" for why, n in reasons.most_common()))
    print(f"{region}: {orders_ok} orders, €{revenue:,} revenue, €{revenue - cost:,} margin")
    return {
        "region": region,
        "orders": orders_ok,
        "rejected": len(rejects),
        "revenue_eur": str(revenue),
        "cost_eur": str(cost),
        "customers": len(by_customer),
        "by_category": {k: str(v) for k, v in sorted(by_category.items())},
        "top_customer": max(by_customer, key=by_customer.__getitem__) if by_customer else None,
    }


def _invalid(o: dict, products: dict, rates: dict) -> str | None:
    if o.get("currency") not in rates:
        return "unknown or missing currency"
    if not o.get("lines"):
        return "no lines"
    for line in o["lines"]:
        if line.get("sku") not in products:
            return f"unknown sku {line.get('sku')}"
        if not isinstance(line.get("qty"), int) or line["qty"] <= 0:
            return "quantity not positive"
    return None


@mk.step(reuse=True)
def check_anomalies(parts: list[dict], history: list[dict]) -> list[str]:
    """What looks off today, per region, against the days before
    (history: their daily summaries' meta, oldest first). An empty list is
    a clean day."""
    flags = []
    for p in parts:
        r = p["region"]
        past = [Decimal(h["regions"][r]["revenue_eur"]) for h in history if r in h.get("regions", {})]
        today = Decimal(p["revenue_eur"])
        if len(past) >= 3:
            mean = statistics.fmean(float(x) for x in past)
            sd = statistics.pstdev(float(x) for x in past) or 1.0
            z = (float(today) - mean) / sd
            if abs(z) > 4 and abs(float(today) - mean) > 0.5 * mean:
                flags.append(f"{r}: revenue €{today:,} is {float(today) / mean:.1f}× its {len(past)}-day mean "
                             f"(€{mean:,.2f})")
        total = p["orders"] + p["rejected"]
        if total and p["rejected"] / total > 0.10:
            flags.append(f"{r}: {p['rejected']} of {total} orders rejected")
    for f in flags:
        log.warning("anomaly: %s", f)
    if not flags:
        print(f"no anomalies against {len(history)} earlier days")
    return flags


@mk.step(reuse=True, output=datasets.shop_daily)
def daily_summary(parts: list[dict], day: str, missing: list[str], flags: list[str], approved_by: str) -> dict:
    """The day's books: per region and category, in EUR. Partial when a
    region is missing. The totals go in the version's meta too, where
    later runs read them without opening the data (ctx.latest_version)."""
    revenue = sum((Decimal(p["revenue_eur"]) for p in parts), Decimal(0))
    cost = sum((Decimal(p["cost_eur"]) for p in parts), Decimal(0))
    categories: dict[str, Decimal] = defaultdict(Decimal)
    for p in parts:
        for c, v in p["by_category"].items():
            categories[c] += Decimal(v)
    summary = {
        "day": day,
        "partial": bool(missing),
        "missing": missing,
        "flags": flags,
        "approved_by": approved_by,
        "orders": sum(p["orders"] for p in parts),
        "rejected": sum(p["rejected"] for p in parts),
        "revenue_eur": str(revenue),
        "margin_eur": str(revenue - cost),
        "regions": {p["region"]: {k: p[k] for k in ("orders", "revenue_eur", "cost_eur", "customers")} for p in parts},
        "categories": {c: str(v) for c, v in sorted(categories.items())},
    }
    out = mk.output()
    (out.path / "summary.json").write_text(json.dumps(summary, indent=1))
    out.meta.update(summary)
    return {"revenue_eur": summary["revenue_eur"], "margin_eur": summary["margin_eur"], "partial": summary["partial"]}


@mk.step(reuse=True, output=datasets.daily_report)
def publish_report(summary: mk.DataVersion, day: str) -> str:
    """The day's report, as Markdown."""
    s = json.loads(summary.path("summary.json").read_text())
    rev = Decimal(s["revenue_eur"])
    lines = [f"# Shop, {day}", ""]
    if s["partial"]:
        lines += [f"> **Partial**: no data from {', '.join(s['missing'])}.", ""]
    if s["flags"]:
        lines += [f"> Approved by {s['approved_by']} despite:"] + [f"> - {f}" for f in s["flags"]] + [""]
    lines += [f"{s['orders']} orders, €{rev:,} revenue, €{Decimal(s['margin_eur']):,} margin "
              f"({Decimal(s['margin_eur']) / rev * 100 if rev else 0:.1f}%); "
              f"{s['rejected']} order{'' if s['rejected'] == 1 else 's'} rejected.", "",
              "| Region | Orders | Revenue | Customers |", "|---|---:|---:|---:|"]
    for r, v in sorted(s["regions"].items(), key=lambda kv: -Decimal(kv[1]["revenue_eur"])):
        lines.append(f"| {r} | {v['orders']} | €{Decimal(v['revenue_eur']):,} | {v['customers']} |")
    lines += ["", "| Category | Revenue |", "|---|---:|"]
    lines += [f"| {c} | €{Decimal(v):,} |" for c, v in sorted(s["categories"].items(), key=lambda kv: -Decimal(kv[1]))]
    text = "\n".join(lines) + "\n"
    (mk.output().path / "report.md").write_text(text)
    print(text, end="")
    return f"€{rev:,}"


@mk.step(reuse=True, output=datasets.monthly_report)
def monthly_rollup(days: list[dict], month: str) -> dict:
    """The month from its days' summaries: a CSV of days and a short Markdown report."""
    days = sorted(days, key=lambda d: d["day"])
    out = mk.output()
    with (out.path / "days.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["day", "orders", "revenue_eur", "margin_eur", "partial", "flags"])
        for d in days:
            w.writerow([d["day"], d["orders"], d["revenue_eur"], d["margin_eur"], d["partial"], len(d["flags"])])
    revenue = sum((Decimal(d["revenue_eur"]) for d in days), Decimal(0))
    margin = sum((Decimal(d["margin_eur"]) for d in days), Decimal(0))
    regions: dict[str, Decimal] = defaultdict(Decimal)
    for d in days:
        for r, v in d["regions"].items():
            regions[r] += Decimal(v["revenue_eur"])
    best = max(days, key=lambda d: Decimal(d["revenue_eur"]))
    partial = [d["day"] for d in days if d["partial"]]
    lines = [f"# Shop, {month}", "",
             f"{len(days)} days, {sum(d['orders'] for d in days):,} orders, €{revenue:,} revenue, €{margin:,} margin.",
             f"Best day: {best['day']} (€{Decimal(best['revenue_eur']):,}).",
             f"Partial days: {', '.join(partial) or 'none'}.", "", "| Region | Revenue | Share |", "|---|---:|---:|"]
    lines += [f"| {r} | €{v:,} | {v / revenue * 100:.1f}% |" for r, v in sorted(regions.items(), key=lambda kv: -kv[1])]
    text = "\n".join(lines) + "\n"
    (out.path / "report.md").write_text(text)
    print(text, end="")
    out.meta.update(revenue_eur=str(revenue), days=len(days))
    return {"days": len(days), "revenue_eur": str(revenue), "partial_days": partial}


@mk.step(reuse=True, output=datasets.dashboard)
def render_dashboard(days: list[dict]) -> str:
    """A small HTML page: revenue per day, stacked by region, an SVG chart."""
    days = sorted(days, key=lambda d: d["day"])
    colors = {"eu": "#4C78A8", "us": "#F58518", "apac": "#54A24B", "latam": "#B279A2"}
    top = max((float(d["revenue_eur"]) for d in days), default=1.0) or 1.0
    w, h, bar = 40 * len(days) + 60, 260, 28
    svg = [f'<svg width="{w}" height="{h + 40}" font-family="sans-serif" font-size="10">']
    for i, d in enumerate(days):
        x, y = 50 + 40 * i, h
        for r in REGIONS:
            v = float(d["regions"].get(r, {}).get("revenue_eur", 0))
            bh = v / top * (h - 20)
            y -= bh
            svg.append(f'<rect x="{x}" y="{y:.1f}" width="{bar}" height="{bh:.1f}" fill="{colors[r]}">'
                       f'<title>{r} {d["day"]}: €{v:,.2f}</title></rect>')
        mark = "*" if d["partial"] else ("!" if d["flags"] else "")
        svg.append(f'<text x="{x + bar / 2}" y="{h + 14}" text-anchor="middle">{d["day"][5:]}{mark}</text>')
    svg.append("</svg>")
    legend = " ".join(f'<span style="color:{c}">■</span> {r}' for r, c in colors.items())
    page = (f"<!doctype html><meta charset=utf-8><title>Shop dashboard</title>"
            f"<h1>Revenue per day (EUR)</h1><p>{legend} · * partial · ! approved despite anomalies</p>"
            + "".join(svg) + "<table border=1 cellpadding=4><tr><th>Day<th>Orders<th>Revenue<th>Margin</tr>"
            + "".join(f"<tr><td>{html.escape(d['day'])}<td>{d['orders']}<td>€{Decimal(d['revenue_eur']):,}"
                      f"<td>€{Decimal(d['margin_eur']):,}</tr>" for d in days) + "</table>")
    (mk.output().path / "dashboard.html").write_text(page)
    print(f"dashboard of {len(days)} days, {days[0]['day']} to {days[-1]['day']}" if days else "empty dashboard")
    return days[-1]["day"] if days else ""


# Where publish_dashboard puts the dashboard for people to open. A hidden
# directory, so moksha dev doesn't take its changes for code changes.
PUBLISH_DIR = Path(os.environ.get("SHOP_PUBLISH_DIR", DATA.parent.parent / ".published"))


# reuse=False: it writes outside moksha, so it must run each time. Its
# fingerprint doesn't hold the branch either, so it asks.
@mk.step(reuse=False)
def publish_dashboard(dashboard: mk.DataVersion) -> str:
    """The dashboard where people open it: on main, the one they see; on a
    branch, beside it, under branches/<branch>/."""
    branch = mk.branch()  # None on main
    where = PUBLISH_DIR / "branches" / branch if branch else PUBLISH_DIR
    where.mkdir(parents=True, exist_ok=True)
    (where / "dashboard.html").write_text(dashboard.path("dashboard.html").read_text())
    print(f"published {where / 'dashboard.html'}" + (f" (branch {branch}: main's is left as it is)" if branch else ""))
    return str(where / "dashboard.html")


# --- returns: polled from an inbox -------------------------------------------

INBOX = DATA / "returns" / "inbox"


@mk.step(reuse=False)
def poll_returns(cursor: str) -> list[dict]:
    """Returns that landed in the inbox after cursor (file names sort by
    arrival: name them <day>-<n>.json), oldest first, at most 50."""
    names = sorted(p.name for p in INBOX.glob("*.json") if p.name > cursor)[:50]
    found = []
    for n in names:
        try:
            found.append({"file": n, **json.loads((INBOX / n).read_text())})
        except json.JSONDecodeError as e:
            found.append({"file": n, "error": str(e)})
    if found:
        print(f"{len(found)} new: {names[0]} … {names[-1]}")
    return found


@mk.step(reuse=True, output=datasets.returns)
def record_returns(returns: list[dict], batch: str) -> dict:
    """A batch of returns as returns.csv; unreadable ones logged and left out."""
    ok = [r for r in returns if "error" not in r]
    for r in returns:
        if "error" in r:
            log.error("%s: not JSON (%s), skipped", r["file"], r["error"])
    with (mk.output().path / "returns.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["file", "order_id", "sku", "qty", "reason"], extrasaction="ignore")
        w.writeheader()
        w.writerows(ok)
    reasons = Counter(r.get("reason", "?") for r in ok)
    print(", ".join(f"{n}× {why}" for why, n in reasons.most_common()) or "nothing readable")
    return {"recorded": len(ok), "skipped": len(returns) - len(ok), "reasons": dict(reasons)}


# --- settlement: an export the payment provider makes, and calls back on ------
#
# The provider (shop/vendor.py, a stand-in) takes a job from a folder and,
# when its export is ready, calls moksha's API to signal the run that asked.
# In real life the job would be an HTTPS request to the provider and the
# export an object in its bucket; the shape is the same.

VENDOR = DATA / "vendor"
VENDOR_JOBS = VENDOR / "jobs"
SETTLEMENT_SIGNAL = "settlement_ready"
SETTLEMENT_COLUMNS = ["region", "currency", "payments", "gross", "fees", "net"]


@mk.step(reuse=False)
def request_settlement(day: str, run_id: str) -> str:
    """Ask the provider for the day's settlement export, telling it which
    run to signal when it is ready. Returns the job's ID.

    The ID comes from the run and the day, so a retry of this step asks
    for the same job again instead of starting a second one."""
    job = f"settle-{day}-{run_id}"
    VENDOR_JOBS.mkdir(parents=True, exist_ok=True)
    f = VENDOR_JOBS / f"{job}.json"
    if f.exists():
        print(f"{job}: already requested")
        return job
    request = {"job": job, "day": day, "callback": {"run": run_id, "signal": SETTLEMENT_SIGNAL}}
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(request, indent=2) + "\n")
    tmp.rename(f)  # the provider never sees half a request
    print(f"{job}: requested; the provider signals {SETTLEMENT_SIGNAL!r} when it's ready")
    return job


@mk.step(reuse=False)
def cancel_settlement(job: str) -> bool:
    """Tell the provider to drop a job nobody waits for any more."""
    VENDOR_JOBS.mkdir(parents=True, exist_ok=True)
    (VENDOR_JOBS / f"{job}.cancel").touch()
    print(f"{job}: cancelled")
    return True


@mk.step(reuse=False, output=datasets.settlements)
def load_settlement(location: str, day: str) -> dict:
    """The provider's export, at the location its callback gave, as the
    day's version of raw.shop_settlements. reuse=False: the file is the
    provider's, and moksha can't fingerprint it."""
    src = Path(location)
    if not src.is_file():
        raise mk.NonRetryable(f"the provider said the export is at {location}, and nothing is there")
    with src.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if rows and list(rows[0]) != SETTLEMENT_COLUMNS:
        raise mk.NonRetryable(f"{src.name}: columns {list(rows[0])}, want {SETTLEMENT_COLUMNS}")
    out = mk.output()
    (out.path / "settlement.csv").write_text(src.read_text())
    net: dict[str, Decimal] = defaultdict(Decimal)
    for r in rows:
        net[r["currency"]] += Decimal(r["net"])
    out.stats["rows"] = len(rows)
    out.meta["net"] = {c: str(v) for c, v in sorted(net.items())}
    print(f"{day}: " + (", ".join(f"{v} {c}" for c, v in sorted(net.items())) or "nothing") + " paid out")
    return {"rows": len(rows), "payments": sum(int(r["payments"]) for r in rows),
            "net": {c: str(v) for c, v in sorted(net.items())}}
