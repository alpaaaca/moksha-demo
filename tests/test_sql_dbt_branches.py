"""The SQL steps, the dbt models and the branch-aware step, without a
server: python -m pytest tests (or python tests/test_sql_dbt_branches.py).

SQL steps and dbt models called directly run their query on DuckDB, on
data versions given to them, and return the result as a DuckDB relation.
Needs duckdb, and dbt-duckdb for the dbt project (make deps).
"""

import json

from helpers import data_version, frame_version

import moksha as mk
from moksha import testing

from revenue import datasets as revenue_datasets
from revenue.in_sql import daily_sql, region_revenue, top_regions
from shop import analytics, steps
from shop.dashboard import refresh_dashboard

ORDERS = "order_id,region,amount\n1,eu,10.50\n2,us,20.00\n3,eu,4.50\n4,apac,5.00\n"


# --- SQL steps ----------------------------------------------------------------


def test_region_revenue_in_sql():
    got = region_revenue(orders=data_version({"orders.csv": ORDERS}), day="2026-10-01")
    assert got.columns == ["day", "region", "orders", "revenue", "share"]
    assert [(r[1], r[2], float(r[3]), r[4]) for r in got.fetchall()] == [
        ("us", 1, 20.0, 0.5), ("eu", 2, 15.0, 0.375), ("apac", 1, 5.0, 0.125)]


def test_top_regions_reads_what_the_pipeline_passes():
    revenue = frame_version(region_revenue(orders=data_version({"orders.csv": ORDERS}), day="2026-10-01"))
    assert [r[0] for r in top_regions(revenue=revenue, min_share=0.3, day="2026-10-01").fetchall()] == ["us", "eu"]


def test_daily_sql_looks_up_the_days_orders():
    orders = mk.DataVersion(id="dv-orders", dataset="raw.orders", partition="2026-10-01")
    r = testing.run(daily_sql, {"day": "2026-10-01"}, versions={revenue_datasets.orders: orders},
                    steps={"extract_orders": {"rows": 4}, "region_revenue": {"$frame": "duckdb", "rows": 3},
                           "top_regions": {"$frame": "duckdb", "rows": 2}})
    assert r.status == "completed", r.message
    rev = next(c for c in r.steps if c.name == "region_revenue")
    assert rev.args == {"orders": mk.DataVersion(id="dv-orders"), "day": "2026-10-01"}
    assert r.result == {"orders": 4, "regions": 3, "top": 2}


# --- the dbt project -----------------------------------------------------------


def sources():
    lines = [json.dumps({"day": f.stem, "region": region, **json.loads(raw)})
             for region in steps.REGIONS for f in sorted((steps.DATA / "orders" / region).glob("*.jsonl"))
             for raw in f.read_text().splitlines()]
    return {"raw.orders": data_version({"orders.jsonl": "\n".join(lines) + "\n"}, "orders"),
            "raw.products": data_version({"products.csv": (steps.DATA / "products.csv").read_text()}, "products"),
            "raw.fx": data_version({"fx.csv": (steps.DATA / "fx.csv").read_text()}, "fx")}


def build_all() -> dict:
    """Every model, in dbt's order, on the real source data: model → data version."""
    m = analytics.models
    built = sources()
    reads = {"regions": [], "stg_order_lines": ["raw.orders"], "stg_products": ["raw.products"], "stg_fx": ["raw.fx"],
             "rejected_orders": ["stg_order_lines", "stg_fx", "stg_products"],
             "order_lines": ["stg_order_lines", "stg_fx", "stg_products", "rejected_orders"],
             "region_days": ["order_lines", "regions"], "category_margin": ["order_lines"], "customers": ["order_lines"]}
    for name, inputs in reads.items():
        built[name] = frame_version(m.steps[name](inputs={k: built[k] for k in inputs}), name)
    return built


def test_the_models_find_what_clean_region_rejects():
    built = build_all()
    m = analytics.models
    why = [r[3] for r in m.steps["rejected_orders"](inputs={k: built[k] for k in
                                                         ("stg_order_lines", "stg_fx", "stg_products")}).fetchall()]
    assert {"unknown or missing currency", "unknown sku ZZ-99", "quantity not positive"} == set(why)
    margins = m.steps["category_margin"](inputs={"order_lines": built["order_lines"]}).fetchall()
    assert {c for c, *_ in margins} == {"accessories", "audio", "computers", "displays", "peripherals"}
    # Each model's tests, on what they read (they raise when one fails).
    m.tests["order_lines"](inputs={"order_lines": built["order_lines"], "regions": built["regions"]})
    for model in ("region_days", "customers", "category_margin"):
        m.tests[model](inputs={model: built[model]})


def test_a_failed_dbt_test_raises():
    bad = data_version({"data.csv": "category,units,revenue_eur,cost_eur,margin_eur,margin_pct\naudio,1,10,12,-2,-20\n"})
    try:
        analytics.models.tests["category_margin"](inputs={"category_margin": bad})
    except Exception as e:  # noqa: BLE001 - which exception is dbt's business
        assert "no_negative_margin" in str(e), e
    else:
        raise AssertionError("no_negative_margin passed on a negative margin")


# --- branches -------------------------------------------------------------------


def test_publish_dashboard_writes_beside_mains_on_a_branch(tmp_path=None):
    import tempfile
    from pathlib import Path

    out = Path(tmp_path or tempfile.mkdtemp())
    steps.PUBLISH_DIR, before = out, steps.PUBLISH_DIR
    try:
        meta = {"day": "2026-10-01", "orders": 1, "revenue_eur": "1", "margin_eur": "1", "partial": False,
                "flags": [], "regions": {}}
        page = data_version({"dashboard.html": "<h1>shop</h1>"}, "dashboard")
        for branch in (None, "pr-7"):
            r = testing.run(refresh_dashboard, {"versions": [mk.DataVersion(id="v", partition="2026-10-01")]},
                            versions={"mart.shop_daily": mk.DataVersion(id="d", meta=meta)},
                            # the real publish_dashboard (mk.branch() is the run's branch), on a real dashboard
                            steps={"render_dashboard": "2026-10-01",
                                   "publish_dashboard": lambda dashboard: steps.publish_dashboard(page)},
                            branch=branch)
            assert r.status == "completed", r.message
            assert r.result["branch"] == branch
            assert r.result["published"] == str(out / "branches" / branch / "dashboard.html" if branch else
                                                out / "dashboard.html")
    finally:
        steps.PUBLISH_DIR = before


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            print("ok", name)
