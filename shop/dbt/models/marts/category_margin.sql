{{ config(tags=['monthly']) }}
-- Revenue, cost and margin per category over everything delivered.
select
    category,
    sum(qty)                                                    as units,
    sum(revenue_eur)                                            as revenue_eur,
    sum(cost_eur)                                               as cost_eur,
    sum(revenue_eur) - sum(cost_eur)                            as margin_eur,
    round((sum(revenue_eur) - sum(cost_eur)) / sum(revenue_eur) * 100, 1) as margin_pct
from {{ ref('order_lines') }}
group by category
order by margin_eur desc
