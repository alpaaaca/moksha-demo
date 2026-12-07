-- One row per order line, as delivered: the orders' lines unnested.
-- Nothing is checked yet: order_lines keeps the good ones.
select
    o.order_id,
    o.day::date      as day,
    o.region,
    o.customer,
    o.currency,
    l.sku,
    l.qty,
    l.unit_price
from {{ source('raw', 'orders') }} as o, unnest(o.lines) as t(l)
