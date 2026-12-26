-- title: IDENTIFIERS rows per holding
-- why: ISIN, ticker and other IDs sit on separate rows, so silver must pivot to one row per HOLDING_ID before joining, or weights are counted 2 or 3 times.
with per_holding as (
    select HOLDING_ID, count(*) as id_rows,
           count(IDENTIFIER_ISIN) filter (where IDENTIFIER_ISIN <> 'N/A') as isins
    from bronze.IDENTIFIERS where dataset_quarter = $quarter group by HOLDING_ID
)
select id_rows as identifier_rows, count(*) as holdings, max(isins) as max_isins_per_holding
from per_holding group by id_rows order by id_rows
