-- model: every holding of the chosen filings, with its asset bucket and issuer key.
-- Buckets: derivative when DERIVATIVE_CAT is set (6 asset codes, also warrants filed as EC);
-- equity for EC/EP Long; cash for STIV; other for the rest, including short and empty payoffs.
-- Issuer key: valid LEI, else the LEI lent by the CUSIP-6 crosswalk, else CUSIP6:<prefix>,
-- else NAME:<upper name>.
select
    f.dataset_quarter,
    f.series_id,
    f.accession_number,
    f.report_date as as_of_date,
    h.holding_id,
    h.issuer_name,
    h.issuer_lei,
    h.issuer_cusip,
    h.isin,
    h.ticker,
    h.asset_cat,
    h.derivative_cat,
    h.payoff_profile,
    h.percentage,
    case
        when h.derivative_cat is not null then 'derivative'
        when h.asset_cat in ('EC', 'EP') and h.payoff_profile = 'Long' then 'equity'
        when h.asset_cat = 'STIV' then 'cash'
        else 'other'
    end as asset_bucket,
    case
        when h.issuer_lei is not null then h.issuer_lei
        when x.lei is not null then x.lei
        when h.issuer_cusip is not null then 'CUSIP6:' || substr(h.issuer_cusip, 1, 6)
        else 'NAME:' || upper(trim(coalesce(h.issuer_name, '')))
    end as issuer_key,
    case
        when h.issuer_lei is not null then 'LEI'
        when x.lei is not null then 'CUSIP6_LEI'
        when h.issuer_cusip is not null then 'CUSIP6'
        else 'NAME'
    end as issuer_key_source
from gold.latest_filing f
join silver.holding h
    on h.accession_number = f.accession_number and h.dataset_quarter = f.dataset_quarter
left join silver.cusip6_crosswalk x
    on x.cusip6 = substr(h.issuer_cusip, 1, 6) and x.dataset_quarter = h.dataset_quarter
where f.dataset_quarter = $quarter
