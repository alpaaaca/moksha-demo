-- A category sold below cost: a wrong price or cost somewhere.
select * from {{ ref('category_margin') }} where margin_eur < 0
