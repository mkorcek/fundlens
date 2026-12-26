-- title: What the CUSIP-6 crosswalk would do for exposure rows without an LEI
-- why: Of the CUSIP-only exposure rows (query 9), how many find exactly one LEI through their CUSIP-6, a dominant one (at least 90 % of the prefix's rows), only ambiguous ones, or none. Only the last two groups depend on the crosswalk decision.
with pairs as (
    select left(ISSUER_CUSIP, 6) as cusip6, ISSUER_LEI as lei, count(*) as n
    from bronze.FUND_REPORTED_HOLDING
    where dataset_quarter = $quarter and ASSET_CAT in ('EC', 'EP')
      and regexp_full_match(ISSUER_LEI, '[A-Z0-9]{18}[0-9]{2}') and ISSUER_LEI <> '00000000000000000000'
      and regexp_full_match(ISSUER_CUSIP, '[0-9A-Z]{9}') and ISSUER_CUSIP not in ('000000000', '999999999')
    group by cusip6, lei
),
prefix as (
    select cusip6, count(*) as leis, max(n) * 1.0 / sum(n) as dominant_share from pairs group by cusip6
),
needs_crosswalk as (
    select left(ISSUER_CUSIP, 6) as cusip6
    from bronze.FUND_REPORTED_HOLDING
    where dataset_quarter = $quarter and ASSET_CAT in ('EC', 'EP') and PAYOFF_PROFILE = 'Long'
      and not (coalesce(regexp_full_match(ISSUER_LEI, '[A-Z0-9]{18}[0-9]{2}'), false)
               and ISSUER_LEI <> '00000000000000000000')
      and regexp_full_match(ISSUER_CUSIP, '[0-9A-Z]{9}') and ISSUER_CUSIP not in ('000000000', '999999999')
)
select
    case when p.cusip6 is null then '1 no LEI known for the prefix (CUSIP6 key)'
         when p.leis = 1 then '2 exactly one LEI'
         when p.dominant_share >= 0.9 then '3 one LEI holds at least 90 %'
         else '4 ambiguous (no LEI above 90 %)' end as crosswalk_outcome,
    count(*) as holding_rows
from needs_crosswalk n
left join prefix p using (cusip6)
group by crosswalk_outcome
order by crosswalk_outcome
