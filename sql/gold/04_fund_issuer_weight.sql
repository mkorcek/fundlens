-- model: weight of each issuer in each fund, by asset bucket, in % of the fund's net assets.
-- This is what the engine reads: exposure uses the equity bucket, the other buckets go to the
-- data quality report.
select
    h.dataset_quarter,
    h.series_id,
    h.accession_number,
    h.as_of_date,
    h.issuer_key,
    i.issuer_name,
    h.asset_bucket,
    sum(h.percentage) as weight_pct,
    count(*) as holding_rows
from gold.fund_holding h
join gold.issuer i on i.issuer_key = h.issuer_key and i.dataset_quarter = h.dataset_quarter
where h.dataset_quarter = $quarter
group by h.dataset_quarter, h.series_id, h.accession_number, h.as_of_date, h.issuer_key,
         i.issuer_name, h.asset_bucket
