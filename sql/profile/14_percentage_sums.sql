-- title: Sum of PERCENTAGE per filing
-- why: The data quality report warns outside 98–102. This shows how often that happens, for all filings with holdings and for equity funds (EC above 80 % of net assets).
with per_filing as (
    select ACCESSION_NUMBER,
           sum(try_cast(PERCENTAGE as double)) as pct_sum,
           sum(try_cast(PERCENTAGE as double)) filter (where ASSET_CAT = 'EC') as ec_sum
    from bronze.FUND_REPORTED_HOLDING
    where dataset_quarter = $quarter
    group by ACCESSION_NUMBER
)
select
    case when pct_sum < 90 then '1 below 90'
         when pct_sum < 98 then '2 90 to 98'
         when pct_sum <= 102 then '3 98 to 102'
         when pct_sum <= 110 then '4 102 to 110'
         else '5 above 110' end as pct_sum_band,
    count(*) as filings,
    count(*) filter (where ec_sum > 80) as equity_fund_filings
from per_filing
group by pct_sum_band
order by pct_sum_band
