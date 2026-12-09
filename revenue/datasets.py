"""Revenue's datasets, each declared once; the steps refer to them."""

import moksha as mk

orders = mk.Dataset("raw.orders", partition="day")
daily_revenue = mk.Dataset("mart.daily_revenue", partition="day")
report = mk.Dataset("reports.revenue", partition="day")
# What in_sql.py's SQL steps write.
region_revenue = mk.Dataset("mart.region_revenue", partition="day")
top_regions = mk.Dataset("mart.top_regions", partition="day")
