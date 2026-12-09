# moksha demo: daily revenue

A [moksha](https://github.com/alpaaaca/moksha) project: one run per day,
`extract_orders` → `daily_revenue` → `revenue_report`, each writing a new
version of its dataset. Source data is `data/orders.csv`; `nightly` runs it
at 03:00 UTC for the day that just ended.

Run it on your machine with `moksha dev`, then on a Kubernetes cluster
(kind) with `helm install` and `moksha deploy`. The same project file,
[moksha.yaml](moksha.yaml), serves both.

| Path | What |
|---|---|
| `moksha.yaml` | the project: its name, how its image is built, its pool of workers (0 to 3) |
| `revenue/` | the pipelines and steps ([pipelines.py](revenue/pipelines.py), [nightly.py](revenue/nightly.py)), and the same in SQL ([in_sql.py](revenue/in_sql.py), [sql/](revenue/sql/)) |
| `shop/` | a bigger example: fan-out, retries, an approval gate, sub-runs, a subscription, a long-running poll ([below](#a-bigger-example-the-shop)), and a dbt project ([shop/dbt/](shop/dbt/)) |
| `tests/` | the pipelines, SQL steps and dbt models tested without a server (`moksha.testing`) |
| `pyproject.toml` | the modules the worker imports (`[tool.moksha]`) |
| `Dockerfile` | the project's image: moksha's worker image and this code |
| `kind/` | a local cluster and registry for the Kubernetes part |

## Setup

Needs Python ≥ 3.12. Download `moksha_0.2.1_<os>_<arch>.tar.gz` (`darwin`
or `linux`, `arm64` or `amd64`) from [the v0.2.1
release](https://github.com/alpaaaca/moksha/releases/tag/v0.2.1); for
example, on an Apple silicon Mac:

```bash
mkdir -p bin
curl -fsSL https://github.com/alpaaaca/moksha/releases/download/v0.2.1/moksha_0.2.1_darwin_arm64.tar.gz | tar -xz -C bin moksha
export PATH=$PWD/bin:$PATH
moksha version
```

Then the Python SDK, in a virtual environment (it isn't on PyPI yet; pip
installs it from the release's tag):

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install "git+https://github.com/alpaaaca/moksha@v0.2.1#subdirectory=sdk/python"
```

## On your machine: `moksha dev`

With the venv active, in this directory:

```bash
moksha dev
```

It starts a server (its state in `.moksha/`, the API and web UI on
http://127.0.0.1:7070) and deploys this project to it as v1: its code in
place, run by the venv's `python3`. In another terminal:

```bash
moksha start daily --param day=2026-10-01 --wait
moksha replay daily --param day=2026-10-01..2026-10-03
```

The pool has no workers while nothing waits (`min: 0`); a run starts one,
a backfill up to three (`max: 3`), and they stop after five minutes with
nothing to run. `moksha dev` prints when.

Things to try:

- **Reuse**: replay the same days again. `extract_orders` runs (it reads
  a source that can change, so it says `reuse=False`), but its output is
  identical, so `daily_revenue` and `revenue_report` (`reuse=True`) are
  reused.
- **Before a backfill**: `moksha replay daily --param
  day=2026-10-01..2026-10-07 --dry-run` starts nothing and says, from
  the latest earlier run of each day, what would be reused and what would
  run again. `--reuse=none` (without `--dry-run`) recomputes everything.
- **The reuse hint**: take `reuse=True` off `revenue_report` and save, then
  replay twice. It runs each time, and the second replay ends with a
  hint: it got the same result as before, so `reuse=True` may help. Put
  it back.
- **Code changes**: change `daily_revenue` in
  [revenue/pipelines.py](revenue/pipelines.py) (say, round to whole units:
  `Decimal("1")`) and save. `moksha dev` deploys v2; replay, and it runs
  again because "its code changed", and `revenue_report` because "an
  input changed".
- **Data changes**: add a row for 2026-10-02 to `data/orders.csv` and
  replay: only that day's `daily_revenue` and report run again.
- **What steps print**: the web UI shows it on each run's page; click a
  step for its output alone. `moksha start daily --param day=2026-10-20`
  (no orders that day) logs a warning.
- **Restarts**: Ctrl-C `moksha dev` during a replay and start it again:
  the runs pick up where they were, and finished steps aren't run again.

`rm -rf .moksha` forgets every run and data version.

## SQL steps, dbt and branches

Three things newer than v0.2.3, so until the next release they need
moksha built from a checkout: with [moksha](https://github.com/alpaaaca/moksha)
cloned beside this directory (`../moksha`), `make setup` builds it into
`bin/`, makes `.venv` with Python 3.13 and installs the SDK, DuckDB and
dbt-duckdb into it. (dbt runs on Python 3.10 to 3.13, and the workers
compile the dbt project with the venv's Python: a venv made with a newer
one has to go first; delete `.venv`.) Then `make dev` as before.

### SQL steps: `mk.sql`

[revenue/in_sql.py](revenue/in_sql.py) is Daily revenue again, with its
transforms as SQL files ([revenue/sql/](revenue/sql/)) that run on DuckDB in
the worker:

```bash
moksha start daily_sql --param day=2026-10-01 --wait
moksha replay daily_sql --param day=2026-10-01..2026-10-07
```

`region_revenue` declares its input with a dataset
(`inputs={"orders": datasets.orders}`): it gets raw.orders' latest data
version for the same day, looked up when the pipeline calls it.
`top_regions` reads what the pipeline passes it, and an argument
(`{{ min_share }}`). Their results are Parquet, in `mart.region_revenue`
and `mart.top_regions`.

Things to try:

- **Reuse**: replay the same days again. DuckDB runs locked down (a query
  can read only its inputs' files), so SQL steps are reused by default:
  `extract_orders` runs, the SQL steps are reused. Change a SQL file and
  save: `moksha dev` deploys and says which steps run again.
- **Lint**: add `now() as at` to `top_regions.sql`'s select and run
  `python -m moksha.lint`: MK011, a reused step whose result changes every
  run. A `read_csv('data/orders.csv')` in the SQL is MK010 (a file read
  directly), and a table that isn't an input MK009.
- **Without a server**: [tests/test_sql_dbt_branches.py](tests/test_sql_dbt_branches.py)
  calls the SQL steps on data versions it makes, and gets DuckDB
  relations back.

### A dbt project, a step per model: `mk.dbt.project`

[shop/dbt/](shop/dbt/) is a dbt project: staging views over three
sources, marts (order lines in EUR, rejected orders, each region's day
against its target, margin per category, customers), a seed and tests.
[shop/analytics.py](shop/analytics.py) maps its sources to datasets that
Python steps write, and `shop_analytics` brings them in and builds it:

```bash
moksha start shop_analytics --wait
moksha start analytics --wait                              # the dbt build on its own
moksha start analytics --param select=tag:daily --wait     # dbt's select syntax
```

`moksha start analytics` reports each model (`analytics.order_lines`)
and its tests (`analytics.order_lines:tests`); each model's result is a
data version of `analytics.<model>` (`moksha datasets`). In the web UI,
the `analytics` pipeline's page opens on its steps graph, there before
it has ever run (moksha knows a dbt project's steps from the project),
and after a build, how that build left each one.

Things to try:

- **Reuse**: build it twice. The second time every model is reused: the
  same compiled SQL on the same inputs.
- **Change one model**: add a column to
  [customers.sql](shop/dbt/models/marts/customers.sql) (say
  `round(sum(revenue_eur) / count(distinct order_id), 2) as avg_order_eur`)
  and save. dbt compiles the project when the workers restart, `moksha dev`
  says `analytics.customers runs again (its code changed)`, and the next
  build runs only it and its tests.
- **A failed test**: make the laptop cost more than it sells for (LT-14's
  `unit_cost_eur` to 2000.00 in `data/shop/products.csv`) and run
  `shop_analytics`: `no_negative_margin` fails
  `analytics.category_margin:tests`, and the build with it. `git checkout
  data/shop/products.csv` after.

### Branches

A run on a branch (`--branch pr-1`) builds its own data versions without
touching main's, and reuses what main built:

```bash
moksha replay daily --param day=2026-10-01..2026-10-03
```

Now change `daily_revenue` (round to whole units: `Decimal("1")`) and
save, then:

```bash
moksha replay daily --branch pr-1 --param day=2026-10-01..2026-10-03
moksha versions mart.daily_revenue --branch pr-1       # FROM: pr-1
moksha versions mart.daily_revenue                     # main's: unchanged
moksha replay daily --param day=2026-10-01..2026-10-03
```

On pr-1, `extract_orders`' output is the same as main's, and
`daily_revenue` runs because its code changed. Back on main, with the same
code, `daily_revenue` and `revenue_report` are **reused from the branch**:
merging data is reusing it, nothing is copied. Put `Decimal("0.01")` back.

A step that writes somewhere moksha doesn't hold asks which branch it is
on. The shop's dashboard is published by `publish_dashboard`
([shop/steps.py](shop/steps.py)) to `.published/dashboard.html`; on a
branch, `mk.branch()` says so, and it writes
`.published/branches/<branch>/dashboard.html` instead:

```bash
moksha replay daily_close --branch pr-1 --param day=2026-10-01..2026-10-03
```

The subscription starts `refresh_dashboard` on pr-1 as well (the branch of
the new versions), and `ctx.branch` is in its result. Schedules start runs
on main only.

## A bigger example: the shop

[shop/](shop/) closes the books of an online shop with four regions
(eu, us, apac, latam), from a month of source data in
[data/shop/](data/shop/) ([generate.py](data/shop/generate.py) writes it,
with a few surprises built in). It deploys with the same project, so
`moksha dev` already runs it; `clean_region` runs on a pool of its own
(`compute` in [moksha.yaml](moksha.yaml)).

Settings are said once and overridden where needed: the shop's steps get
their retries and timeout from `mk.defaults` in
[shop/\_\_init\_\_.py](shop/__init__.py), and `fx_rates` and `clean_region`
say their own on their `@mk.step`. Its datasets are declared once, in
[shop/datasets.py](shop/datasets.py), and everything else refers to them.

| Pipeline | What it shows |
|---|---|
| `daily_close` ([close.py](shop/close.py)) | fan-out with `step_async`/`gather` and `max_parallel`; retries with backoff (a flaky FX API, a late file), `NonRetryable`, catching `StepFailed` to close a day partial; a gate that compares the day with the week before (`ctx.latest_version` and the versions' meta) and waits for a person (`wait_signal`, with a timeout) |
| `month_end` ([month.py](shop/month.py)) | closes the month's open days as sub-runs (`ctx.run`, `RunFailed`), then rolls the month up |
| `refresh_dashboard` ([dashboard.py](shop/dashboard.py)) | starts by itself on new daily summaries (`Subscription`, debounced), redraws an HTML dashboard; `Keep` retention; publishes it, elsewhere on a branch (`mk.branch()`) |
| `watch_returns` ([returns.py](shop/returns.py)) | a run that polls an inbox until told to stop: a signal wait as an interruptible sleep, `continue_as_new` to keep its history short |
| `settlement` ([settlement.py](shop/settlement.py)) | waits for an outside system: asks the payment provider for an export, then waits for its callback (`wait_signal` with a deadline), and loads what the callback points at; cancels the job when no callback comes |
| `shop_analytics` ([analytics.py](shop/analytics.py)) | Python brings the data in, a dbt project ([shop/dbt/](shop/dbt/)) transforms it, a step per model ([above](#a-dbt-project-a-step-per-model-mkdbtproject)) |

With `moksha dev` running:

```bash
moksha replay daily_close --param day=2026-10-01..2026-10-16
```

Sixteen days close, four regions each; latam's file for 10-09 never
came, so its extract retries three times and that day closes partial.
`fx_rates` fails about one call in three (`FX_FAILURE_RATE`): the step
pages show its attempts. A few seconds after the last day,
`refresh_dashboard` runs once for all of them.

```bash
moksha start daily_close --param day=2026-10-17
```

The flash sale: apac sells six times its weekly mean, and the run stops
to wait for a person (the web UI says so). Approve it, with the run ID
`moksha start` printed:

```bash
moksha signal <run> approve --data '{"by": "ana"}'
```

or reject it (`--data '{"by": "ana", "reject": "duplicated feed"}'`):
the run fails, and the day stays open. Then the rest of the month:

```bash
moksha start month_end --param month=2026-10 --wait
```

It finds 10-18 to 10-31 not closed, closes each in a sub-run
(auto-approved), and writes the month's report. Run it again: no sub-runs,
and `monthly_rollup` is reused.

Things to try:

- **Returns**: `moksha start watch_returns`, then drop a file into the
  inbox: `echo '{"order_id": 50012, "sku": "MS-02", "qty": 1, "reason":
  "defective"}' > data/shop/returns/inbox/2026-10-21-0001.json`. It
  records it within 15 seconds; after 20 polls it continues as a new
  run. `moksha signal <run> stop` ends it.
- **An outside system that calls back**: run the stand-in payment
  provider in a terminal of its own (`make vendor`), then `make settlement
  DAY=2026-10-03`. The run asks for the export and waits; about 10 seconds
  later [vendor.py](shop/vendor.py) calls moksha's API with plain HTTP
  (`RunService/SignalRun`), and the run loads the export. `make vendor
  SILENT=1` never calls back: with `WAIT=1` the run gives up after a
  minute and cancels the job. `DAY=2026-11-01` has no payments, and the
  provider's "failed" fails the run with its reason.
- **A source fixed late**: copy `data/shop/orders/latam/2026-10-08.jsonl`
  to `2026-10-09.jsonl` and replay 10-09: latam is in, the other
  regions' cleans are reused, and the dashboard redraws.
- **Tests**: `python -m pytest tests` (or `make test`) runs every branch
  above against scripted results, and the SQL steps and dbt models on
  real data, in a few seconds.

## On Kubernetes: kind, `helm install`, `moksha deploy`

Needs [kind](https://kind.sigs.k8s.io), kubectl, Helm, and Docker or
podman. Stop `moksha dev` first: both use port 7070.

```bash
./kind/up.sh                   # a cluster "moksha" and a registry at localhost:5001
helm install moksha oci://ghcr.io/alpaaaca/charts/moksha --version 0.2.1 \
  --kube-context kind-moksha -n moksha --create-namespace
kubectl --context kind-moksha -n moksha rollout status deploy/moksha
kubectl --context kind-moksha -n moksha port-forward svc/moksha 7070   # leave it running
```

The chart installs only the server; the server runs what you deploy to
it. The [Dockerfile](Dockerfile) installs DuckDB and dbt-duckdb and
compiles the dbt project once; for the SQL steps, dbt and branches its
base image must be a worker built from moksha's checkout (the Dockerfile
says how). In another terminal, here:

```bash
moksha deploy --push
```

It builds the image (`Dockerfile`), shows what would run again, pushes it
to the registry and deploys it by digest. The server makes the pool a
Deployment, `moksha-revenue-default-v1`, with no pods yet. Start a
backfill of two months and watch them come:

```bash
kubectl --context kind-moksha -n moksha get pods -w     # in a third terminal
moksha replay daily --param day=2026-09-01..2026-10-31
```

The first run starts a pod; with 61 runs waiting, the pool grows to
three (`max: 3`), and goes back to none five minutes after the work is
done. `curl -s http://127.0.0.1:7070/v1/pools` shows each decision and
why. The web UI is at http://127.0.0.1:7070, the
same as with `moksha dev`.

Things to try:

- **A new version**: change `daily_revenue` and `moksha deploy --push`
  again. The server creates `moksha-revenue-default-v2` and deletes v1's
  Deployment; its pods finish what they run first. `moksha projects`
  shows what runs.
- **The server restarts**: `kubectl --context kind-moksha -n moksha
  delete pod -l app.kubernetes.io/component=server` during a backfill.
  The port-forward and `moksha replay` stop with the pod; start the
  port-forward again once the new one is ready. Its state is on a
  volume, the workers retry until it is back, and the runs go on: the
  web UI shows them finishing.
- **Remove the project**: `moksha delete revenue` deletes its
  Deployments.

When you're done:

```bash
./kind/down.sh                 # the cluster and the registry
```

The cluster here keeps data versions on the server's volume. For a real
one, give the chart an S3 bucket, and push your images to a registry
your cluster pulls from: moksha's [deploy.md](https://github.com/alpaaaca/moksha/blob/main/docs/deploy.md#kubernetes-the-helm-chart).
