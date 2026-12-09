-- The regions that bring at least min_share of the day's revenue. Its
-- input is the data version the pipeline passes (region_revenue's), and
-- min_share is the step's argument.
select region, revenue, share
from {{ input("revenue") }}
where share >= {{ min_share }}
order by revenue desc
