{{ config(tags=['daily']) }}
-- Each region's day against its target (the regions seed).
select
    d.day,
    d.region,
    r.name                                          as region_name,
    d.orders,
    d.revenue_eur,
    r.daily_target_eur,
    round(d.revenue_eur / r.daily_target_eur, 2)    as of_target
from (
    select day, region, count(distinct order_id) as orders, sum(revenue_eur) as revenue_eur
    from {{ ref('order_lines') }}
    group by all
) d
join {{ ref('regions') }} r on r.code = d.region
order by d.day, d.region
