# The project's image: moksha's worker and this code. The worker imports
# the modules in pyproject.toml ([tool.moksha]).
#
# SQL steps, dbt and branches need a worker newer than v0.2.3: until the
# next release, build it from moksha's checkout and use it here:
#   docker build -t localhost:5001/moksha-worker:dev ../moksha/sdk/python
#   docker push localhost:5001/moksha-worker:dev
#   and in moksha.yaml, build.args: {WORKER_IMAGE: localhost:5001/moksha-worker:dev}
ARG WORKER_IMAGE=ghcr.io/alpaaaca/moksha-worker:0.2.1
FROM ${WORKER_IMAGE}
USER root
# DuckDB for SQL steps and dbt models; dbt-duckdb to compile shop/dbt once,
# here, so the workers don't on every start.
RUN pip install --no-cache-dir "duckdb>=1.1" "dbt-duckdb>=1.9"
COPY pyproject.toml /app/
COPY revenue /app/revenue
COPY shop /app/shop
COPY data /app/data
RUN cd /app/shop/dbt && dbt compile --profiles-dir . && rm -rf logs
# publish_dashboard's directory: /app is read-only for the worker.
ENV SHOP_PUBLISH_DIR=/tmp/published
USER worker
