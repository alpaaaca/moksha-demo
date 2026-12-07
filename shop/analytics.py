"""The shop's analytics: a dbt project, run by moksha a step per model.

    moksha start shop_analytics --wait
    moksha start shop_analytics --param select=tag:daily --wait
    moksha start analytics --wait                       # the dbt build on its own

Python brings the data in (extract_all_orders, load_catalog,
load_fx_history: each a dataset), and the dbt project in shop/dbt/
transforms it. mk.dbt.project maps the project's sources to those
datasets and makes, for a project named analytics:

- a step per model and seed, analytics.<model>, whose result is a data
  version of the dataset analytics.<model> (Parquet);
- a step per model's tests, analytics.<model>:tests, after the model;
- a pipeline, analytics, that builds the models select= picks, layer by
  layer (ctx.run(models.build, select="tag:daily")).

Models run on DuckDB in the worker, locked down like mk.sql steps: a
model reads only its inputs, so it is reused when neither its compiled SQL
nor what it reads changed. Run it twice and the second build reuses every
model. Change one model and only it, and what reads it, runs again.

dbt compiles the project when its files are newer than target/ (on the
worker's start; moksha dev restarts them on a change): the venv needs
dbt-duckdb (make deps). The image compiles it once when it is built.
"""

import json

import moksha as mk

from . import datasets
from .steps import DATA, REGIONS, load_catalog

models = mk.dbt.project("shop/dbt", sources={"raw.orders": datasets.all_orders, "raw.products": datasets.products,
                                             "raw.fx": datasets.fx_history})


@mk.step(reuse=False, output=datasets.all_orders)
def extract_all_orders() -> dict:
    """Every order every region delivered so far, as one JSON-lines file,
    each order with its day and region."""
    lines = []
    for region in REGIONS:
        for f in sorted((DATA / "orders" / region).glob("*.jsonl")):
            for raw in f.read_text().splitlines():
                lines.append(json.dumps({"day": f.stem, "region": region, **json.loads(raw)}))
    out = mk.output()
    (out.path / "orders.jsonl").write_text("\n".join(lines) + "\n")
    out.stats["orders"] = len(lines)
    print(f"{len(lines)} orders from {len(REGIONS)} regions")
    return {"orders": len(lines)}


@mk.step(reuse=False, output=datasets.fx_history)
def load_fx_history() -> dict:
    """Every day's exchange rates (per EUR) the rates feed has."""
    text = (DATA / "fx.csv").read_text()
    (mk.output().path / "fx.csv").write_text(text)
    return {"rates": len(text.splitlines()) - 1}


@mk.pipeline(title="Shop analytics (dbt)", group="shop")
def shop_analytics(ctx, select: str = "", exclude: str = ""):
    """Brings the shop's orders, catalog and rates in, then builds the dbt models select picks."""
    ctx.gather([ctx.step_async(extract_all_orders), ctx.step_async(load_catalog), ctx.step_async(load_fx_history)])
    built = ctx.run(models.build, select=select, exclude=exclude)
    return {"built": sorted(built["versions"]), "reused": built["reused"], "tested": built["tested"]}
