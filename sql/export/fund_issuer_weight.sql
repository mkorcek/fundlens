-- The published data file: each fund's companies, and one total per fund for every other bucket.
-- The app only ever names equity issuers, so the names of loans, repos and the like stay behind.
select dataset_quarter, series_id, issuer_key, issuer_name, asset_bucket, weight_pct, holding_rows
from gold.fund_issuer_weight
where dataset_quarter = $quarter and asset_bucket = 'equity'
union all
select
    dataset_quarter, series_id, 'TOTAL' as issuer_key, '' as issuer_name, asset_bucket,
    sum(weight_pct) as weight_pct, cast(sum(holding_rows) as bigint) as holding_rows
from gold.fund_issuer_weight
where dataset_quarter = $quarter and asset_bucket <> 'equity'
group by dataset_quarter, series_id, asset_bucket
