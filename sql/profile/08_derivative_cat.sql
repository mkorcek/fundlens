-- title: DERIVATIVE_CAT by ASSET_CAT
-- why: Checks which asset categories carry derivatives: the derivatives bucket must cover all of them, not only DE.
select ASSET_CAT as asset_cat, DERIVATIVE_CAT as derivative_cat, count(*) as holding_rows
from bronze.FUND_REPORTED_HOLDING
where dataset_quarter = $quarter and DERIVATIVE_CAT is not null
group by ASSET_CAT, DERIVATIVE_CAT
order by holding_rows desc
