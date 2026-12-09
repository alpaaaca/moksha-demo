{{ config(tags=['monthly']) }}
-- One row per customer: how much, how often, since when.
select
    customer,
    min(region)                     as region,
    count(distinct order_id)        as orders,
    sum(revenue_eur)                as revenue_eur,
    min(day)                        as first_day,
    max(day)                        as last_day
from {{ ref('order_lines') }}
group by customer
order by revenue_eur desc
