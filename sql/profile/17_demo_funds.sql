-- title: Demo funds (golden values in PLAN.md)
-- why: The demo portfolio's tickers, their series and filing, holding rows and percentage sums. Expected: VOO 520 rows / 100.09, QQQ 105 / 100.28, VUG 152 / 100.27, VTI 3,546 / 100.47.
select t.ticker, t.series_id, s.ACCESSION_NUMBER as accession_number, s.REPORT_DATE as report_date,
       count(h.HOLDING_ID) as holding_rows, round(sum(try_cast(h.PERCENTAGE as double)), 2) as pct_sum
from ref.fund_tickers t
join bronze.FUND_REPORTED_INFO i on i.SERIES_ID = t.series_id and i.dataset_quarter = $quarter
join bronze.SUBMISSION s on s.ACCESSION_NUMBER = i.ACCESSION_NUMBER and s.dataset_quarter = $quarter
left join bronze.FUND_REPORTED_HOLDING h on h.ACCESSION_NUMBER = i.ACCESSION_NUMBER and h.dataset_quarter = $quarter
where t.ticker in ('VOO', 'QQQ', 'VUG', 'VTI') and t.dataset_quarter = $quarter
group by all
order by t.ticker
