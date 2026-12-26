-- title: Issuer key coverage in exposure rows (EC/EP, Long)
-- why: Which step of the issuer-key rule each exposure row would use. Placeholder CUSIPs (000000000, 999999999) and invalid LEIs count as missing.
with h as (
    select
        ISSUER_LEI is not null and regexp_full_match(ISSUER_LEI, '[A-Z0-9]{18}[0-9]{2}')
            and ISSUER_LEI <> '00000000000000000000' as has_lei,
        ISSUER_CUSIP is not null and regexp_full_match(ISSUER_CUSIP, '[0-9A-Z]{9}')
            and ISSUER_CUSIP not in ('000000000', '999999999') as has_cusip
    from bronze.FUND_REPORTED_HOLDING
    where dataset_quarter = $quarter and ASSET_CAT in ('EC', 'EP') and PAYOFF_PROFILE = 'Long'
)
select
    case when has_lei then '1 valid LEI'
         when has_cusip then '2 CUSIP only (crosswalk or CUSIP6 key)'
         else '3 neither (NAME key)' end as key_source,
    count(*) as holding_rows,
    round(100.0 * count(*) / sum(count(*)) over (), 1) as pct
from h
group by key_source
order by key_source
