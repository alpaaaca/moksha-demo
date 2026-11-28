"""The shop's datasets, each declared once: name, partition and retention
here, and everywhere else refers to them (steps in output=, the dashboard
in its subscription, the close and month end in ctx.latest_version)."""

import moksha as mk

products = mk.Dataset("ref.products", keep=mk.Keep(versions=5))
fx = mk.Dataset("ref.fx", partition="day")
orders = mk.Dataset("raw.shop_orders", partition="shard", keep=mk.Keep(versions=3))
clean_orders = mk.Dataset("staging.shop_orders", partition="shard", keep=mk.Keep(versions=3))
returns = mk.Dataset("staging.shop_returns", partition="batch", keep=mk.Keep(versions=1))
shop_daily = mk.Dataset("mart.shop_daily", partition="day")
daily_report = mk.Dataset("reports.shop_daily", partition="day")
monthly_report = mk.Dataset("reports.shop_monthly", partition="month")
dashboard = mk.Dataset("reports.shop_dashboard", keep=mk.Keep(versions=10))
