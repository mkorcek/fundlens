-- model: one row per reported holding, typed, with its ISIN and ticker pivoted from IDENTIFIERS.
-- IDENTIFIERS has 1 to 3 rows per holding, so it is pivoted before the join (profile query 16).
-- Invalid identifiers become NULL: an LEI must be 20 characters and not all zeros, a CUSIP 9
-- characters and not the placeholders 000000000 or 999999999. PAYOFF_PROFILE 'N/A' becomes NULL.
with ids as (
    select
        HOLDING_ID,
        max(case when IDENTIFIER_ISIN <> 'N/A' then IDENTIFIER_ISIN end) as isin,
        max(case when IDENTIFIER_TICKER <> 'N/A' then IDENTIFIER_TICKER end) as ticker
    from bronze.IDENTIFIERS
    where dataset_quarter = $quarter
    group by HOLDING_ID
)
select
    h.dataset_quarter,
    h.ACCESSION_NUMBER as accession_number,
    h.HOLDING_ID as holding_id,
    h.ISSUER_NAME as issuer_name,
    case when length(h.ISSUER_LEI) = 20 and h.ISSUER_LEI <> '00000000000000000000'
         then h.ISSUER_LEI end as issuer_lei,
    case when length(h.ISSUER_CUSIP) = 9 and h.ISSUER_CUSIP not in ('000000000', '999999999')
         then h.ISSUER_CUSIP end as issuer_cusip,
    h.ISSUER_TITLE as issuer_title,
    ids.isin,
    ids.ticker,
    cast(h.BALANCE as decimal(28, 12)) as balance,
    h.UNIT as unit,
    h.CURRENCY_CODE as currency_code,
    cast(h.CURRENCY_VALUE as decimal(28, 12)) as currency_value,
    cast(h.EXCHANGE_RATE as decimal(28, 12)) as exchange_rate,
    cast(h.PERCENTAGE as decimal(18, 12)) as percentage,
    case when h.PAYOFF_PROFILE = 'N/A' then null else h.PAYOFF_PROFILE end as payoff_profile,
    h.ASSET_CAT as asset_cat,
    h.DERIVATIVE_CAT as derivative_cat,
    h.ISSUER_TYPE as issuer_type,
    h.INVESTMENT_COUNTRY as investment_country
from bronze.FUND_REPORTED_HOLDING h
left join ids on ids.HOLDING_ID = h.HOLDING_ID
where h.dataset_quarter = $quarter
