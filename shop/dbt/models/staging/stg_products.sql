select sku, name, category, unit_cost_eur::decimal(10, 2) as unit_cost_eur
from {{ source('raw', 'products') }}
