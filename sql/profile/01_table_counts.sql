-- title: Rows per table
-- why: Confirms what was loaded for the quarter before anything is profiled.
select 'bronze.SUBMISSION' as table_name, count(*) as row_count from bronze.SUBMISSION where dataset_quarter = $quarter
union all select 'bronze.REGISTRANT', count(*) from bronze.REGISTRANT where dataset_quarter = $quarter
union all select 'bronze.FUND_REPORTED_INFO', count(*) from bronze.FUND_REPORTED_INFO where dataset_quarter = $quarter
union all select 'bronze.FUND_REPORTED_HOLDING', count(*) from bronze.FUND_REPORTED_HOLDING where dataset_quarter = $quarter
union all select 'bronze.IDENTIFIERS', count(*) from bronze.IDENTIFIERS where dataset_quarter = $quarter
union all select 'ref.fund_tickers', count(*) from ref.fund_tickers where dataset_quarter = $quarter
