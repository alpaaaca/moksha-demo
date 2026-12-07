select day::date as day, currency, per_eur::decimal(12, 4) as per_eur
from {{ source('raw', 'fx') }}
