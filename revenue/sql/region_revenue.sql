-- Revenue per region for one day: the same numbers as daily_revenue in
-- pipelines.py, in SQL. The input is raw.orders for the output's day (the
-- latest data version, looked up when the pipeline calls the step), and
-- the partition tag is that day, as a literal.
select
    {{ partition }}::date                               as day,
    region,
    count(*)                                            as orders,
    sum(amount::decimal(12, 2))                         as revenue,
    round(sum(amount) / sum(sum(amount)) over (), 4)    as share
from {{ input("orders") }}
group by region
order by revenue desc
