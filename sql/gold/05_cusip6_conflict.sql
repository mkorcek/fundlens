-- model: CUSIP-6 prefixes that carry several LEIs, for the data quality report. Holdings without
-- an LEI under such a prefix key on CUSIP6 unless one LEI holds at least 90 % (lei is then set).
select
    dataset_quarter,
    cusip6,
    lei_count,
    prefix_rows,
    top_lei,
    top_lei_rows,
    lei
from silver.cusip6_crosswalk
where dataset_quarter = $quarter and lei_count > 1
