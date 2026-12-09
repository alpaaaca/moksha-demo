{{ config(tags=['daily']) }}
-- Orders left out of order_lines, with why: the same rules as the shop's
-- clean_region step (an unknown currency or sku, a quantity not positive).
select distinct
    l.order_id,
    l.day,
    l.region,
    case
        when fx.currency is null then 'unknown or missing currency'
        when p.sku is null then 'unknown sku ' || l.sku
        else 'quantity not positive'
    end as why
from {{ ref('stg_order_lines') }} l
left join {{ ref('stg_fx') }} fx on fx.day = l.day and fx.currency = l.currency
left join {{ ref('stg_products') }} p on p.sku = l.sku
where fx.currency is null or p.sku is null or l.qty <= 0
