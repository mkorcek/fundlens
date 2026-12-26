-- title: CUSIP values in all holdings
-- why: Placeholder CUSIPs must be treated as missing, or the CUSIP-6 fallback merges unrelated issuers.
select
    case when ISSUER_CUSIP is null then '(empty)'
         when ISSUER_CUSIP in ('N/A', '000000000', '999999999') then ISSUER_CUSIP
         when regexp_full_match(ISSUER_CUSIP, '[0-9A-Z]{9}') then '9-character CUSIP'
         else 'other' end as cusip_value,
    count(*) as holding_rows
from bronze.FUND_REPORTED_HOLDING
where dataset_quarter = $quarter
group by cusip_value
order by holding_rows desc
