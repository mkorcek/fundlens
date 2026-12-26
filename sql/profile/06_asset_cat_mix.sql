-- title: ASSET_CAT mix
-- why: V1 exposure uses EC and EP long positions only; every other category becomes a bucket in the data quality report.
select
    ASSET_CAT as asset_cat,
    count(*) as holding_rows,
    round(100.0 * count(*) / sum(count(*)) over (), 2) as pct_of_rows,
    count(*) filter (where PAYOFF_PROFILE = 'Long') as long_rows,
    count(*) filter (where PAYOFF_PROFILE = 'Short') as short_rows,
    count(*) filter (where DERIVATIVE_CAT is not null) as derivative_rows
from bronze.FUND_REPORTED_HOLDING
where dataset_quarter = $quarter
group by ASSET_CAT
order by holding_rows desc
