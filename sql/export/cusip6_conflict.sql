-- The published data file: how split a CUSIP prefix is. The prefix is replaced before it is
-- written (fundlens.export).
select dataset_quarter, cusip6, lei_count, cast(prefix_rows as bigint) as prefix_rows, top_lei_rows
from gold.cusip6_conflict
where dataset_quarter = $quarter
