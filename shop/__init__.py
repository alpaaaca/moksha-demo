"""The shop: a bigger moksha example than revenue/.

    steps.py      the steps: extract, clean, check, summarize, render
    close.py      daily_close: one day's books, four regions in parallel,
                  an anomaly gate that waits for a person's approval
    month.py      month_end: closes the days still open (sub-runs), then rolls up
    dashboard.py  refresh_dashboard: starts by itself when a day is closed
    returns.py    watch_returns: a long-running poll of an inbox, continue_as_new
    settlement.py settlement: asks the payment provider for an export, waits
                  for its callback (a signal, with a deadline)
    vendor.py     the provider, a stand-in: python -m shop.vendor

    datasets.py   the datasets the steps write, declared once

The source data is in data/shop/ (data/shop/generate.py writes it).

The settings below hold for every step in the shop; a step that needs
something else says so on its own @mk.step (fx_rates: its own retries
and timeout; clean_region: the compute queue), and that wins.
"""

import moksha as mk

# A failed step is retried three times, waiting 2s, 4s, 8s: a late file or
# a flaky source often recovers within that. Nothing runs past 5 minutes.
mk.defaults(retry=mk.Retry(limit=3, backoff="exponential", initial=2, max=10), timeout="5m")
