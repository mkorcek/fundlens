-- Each portfolio position, its series from the SEC ticker map, and the series' chosen filing for
-- the quarter. A NULL series means the ticker is unknown; a NULL accession means no filing.
-- The ticker map is the snapshot taken when the quarter was loaded, so old quarters keep
-- resolving after the SEC's current list changes.
select
    p.position_no,
    p.ticker,
    p.amount_usd,
    t.series_id,
    f.series_name,
    f.accession_number,
    f.cik,
    f.sub_type,
    f.report_date,
    f.net_assets
from portfolio_position p
left join ref.fund_tickers t on t.ticker = p.ticker and t.dataset_quarter = $quarter
left join gold.latest_filing f on f.series_id = t.series_id and f.dataset_quarter = $quarter
order by p.position_no
