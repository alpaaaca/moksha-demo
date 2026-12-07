"""Daily revenue in SQL: the same day, with SQL steps run on DuckDB.

    moksha start daily_sql --param day=2026-10-01 --wait
    moksha replay daily_sql --param day=2026-10-01..2026-10-07

extract_orders is the Python step of pipelines.py (a source moksha can't
see, so reuse=False). The two steps after it are SQL files, made steps by
mk.sql:

- region_revenue (sql/region_revenue.sql) reads raw.orders, declared with
  its dataset in inputs=: the step gets that dataset's latest data version
  for the same day, looked up when the pipeline calls it (and recorded,
  so every replay sees the same one). It writes mart.region_revenue.
- top_regions (sql/top_regions.sql) reads the data version the pipeline
  passes it (inputs={"revenue": None}) and an argument, min_share. Its
  output is partitioned by day, so the pipeline passes day= too.

DuckDB runs locked down in the worker: a query can read only its inputs'
files, and write only its own data version. So moksha knows everything a
SQL step reads, and SQL steps are reused by default: they run again when
the SQL file changes ("code changed") or an input does.

`python -m moksha.lint` checks the SQL too: a table that isn't an input
(MK009), a file read directly (MK010), now() in a reused step (MK011).
"""

import moksha as mk

from . import datasets
from .pipelines import extract_orders

region_revenue = mk.sql("revenue/sql/region_revenue.sql", inputs={"orders": datasets.orders},
                        output=datasets.region_revenue)
top_regions = mk.sql("revenue/sql/top_regions.sql", inputs={"revenue": None}, output=datasets.top_regions)


@mk.pipeline(title="Daily revenue in SQL", group="revenue")
def daily_sql(ctx, day: str, min_share: float = 0.25):
    """Orders for one day, then revenue per region and the top regions, in SQL on DuckDB."""
    orders = ctx.step(extract_orders, day)
    revenue = ctx.step(region_revenue, day=day)                 # SQL steps are called by keyword
    top = ctx.step(top_regions, revenue=revenue, min_share=min_share, day=day)
    return {"orders": orders.result["rows"], "regions": revenue.result["rows"], "top": top.result["rows"]}
