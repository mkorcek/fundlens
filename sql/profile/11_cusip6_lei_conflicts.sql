-- title: CUSIP-6 prefixes with more than one LEI (equity rows), largest first
-- why: The crosswalk borrows an LEI through CUSIP-6, so a prefix with several LEIs needs a rule. Decided (2026-12-07): lend an LEI only when it holds at least 90 % of the prefix's rows, otherwise key on CUSIP6; conflicts go to the data quality report.
with pairs as (
    select left(ISSUER_CUSIP, 6) as cusip6, ISSUER_LEI as lei, min(ISSUER_NAME) as issuer_name, count(*) as n
    from bronze.FUND_REPORTED_HOLDING
    where dataset_quarter = $quarter and ASSET_CAT in ('EC', 'EP')
      and regexp_full_match(ISSUER_LEI, '[A-Z0-9]{18}[0-9]{2}') and ISSUER_LEI <> '00000000000000000000'
      and regexp_full_match(ISSUER_CUSIP, '[0-9A-Z]{9}') and ISSUER_CUSIP not in ('000000000', '999999999')
    group by cusip6, lei
),
ranked as (
    select *, row_number() over (partition by cusip6 order by n desc, lei) as rk,
              count(*) over (partition by cusip6) as leis, sum(n) over (partition by cusip6) as rows_total
    from pairs
)
-- the prefix itself is not shown (CUSIPs are licensed), nor a CUSIP filed in the name field
select max(case when regexp_full_match(issuer_name, '[0-9]{3}[0-9A-Z]{5}[0-9]') then '(a CUSIP, filed as the name)'
                else issuer_name end) filter (where rk = 1) as issuer_name, max(leis) as leis,
       max(lei) filter (where rk = 1) as majority_lei, max(n) filter (where rk = 1) as majority_rows,
       max(rows_total) - max(n) filter (where rk = 1) as other_rows
from ranked
where leis > 1
group by cusip6
order by max(rows_total) desc
limit 15
