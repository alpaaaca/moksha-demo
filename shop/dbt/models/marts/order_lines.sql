{{ config(tags=['daily']) }}
-- The good order lines, in EUR, with their cost. An order with one bad
-- line is left out whole (rejected_orders says why).
select
    l.order_id,
    l.day,
    l.region,
    l.customer,
    l.sku,
    p.category,
    l.qty,
    round(l.unit_price * l.qty / fx.per_eur, 2)::decimal(12, 2) as revenue_eur,
    (p.unit_cost_eur * l.qty)::decimal(12, 2)                   as cost_eur
from {{ ref('stg_order_lines') }} l
join {{ ref('stg_fx') }} fx on fx.day = l.day and fx.currency = l.currency
join {{ ref('stg_products') }} p on p.sku = l.sku
where l.order_id not in (select order_id from {{ ref('rejected_orders') }})
