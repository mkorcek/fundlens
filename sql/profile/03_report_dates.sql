-- title: Report (as-of) dates
-- why: Funds report as of different month-ends; the reports must show the as-of date per fund. Amendments of old periods show up here.
select
    strftime(strptime(REPORT_DATE, '%d-%b-%Y'), '%Y-%m') as report_month,
    count(*) as filings,
    count(*) filter (where SUB_TYPE = 'NPORT-P/A') as amendments
from bronze.SUBMISSION
where dataset_quarter = $quarter
group by report_month
order by report_month
