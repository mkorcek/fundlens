-- title: PAYOFF_PROFILE mix
-- why: Long, Short, the literal N/A (derivatives) and empty. Only Long counts as exposure.
select coalesce(PAYOFF_PROFILE, '(empty)') as payoff_profile, count(*) as holding_rows
from bronze.FUND_REPORTED_HOLDING
where dataset_quarter = $quarter
group by payoff_profile
order by holding_rows desc
