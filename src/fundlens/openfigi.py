"""Ask OpenFIGI, a free public service, which security an ISIN belongs to.

The SEC's data has no ISINs for the funds themselves, only for what they hold. Only the ISINs are
sent, never amounts. Without an API key, OpenFIGI takes 10 ISINs per request and 25 requests per
minute (https://www.openfigi.com/api/documentation).
"""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass

URL = "https://api.openfigi.com/v3/mapping"
BATCH = 10
TIMEOUT_SECONDS = 5


class LookupUnavailable(RuntimeError):
    """OpenFIGI did not answer, or not in the form that it documents."""


@dataclass(frozen=True)
class Security:
    name: str
    us_ticker: str | None  # its ticker in the US; a ticker on another exchange is not returned


def look_up(isins: Sequence[str], url: str = URL) -> dict[str, Security | None]:
    """Each ISIN's security; None for an ISIN that OpenFIGI does not know."""
    found: dict[str, Security | None] = {}
    for start in range(0, len(isins), BATCH):
        batch = isins[start : start + BATCH]
        answers = _post(url, [{"idType": "ID_ISIN", "idValue": isin} for isin in batch])
        for isin, answer in zip(batch, answers, strict=True):
            if "error" in answer and "No identifier found" not in str(answer["error"]):
                raise LookupUnavailable(str(answer["error"]))
            found[isin] = _security(isin, answer.get("data") or [])
    return found


def _post(url: str, jobs: list[dict[str, str]]) -> list[dict]:
    request = urllib.request.Request(
        url, json.dumps(jobs).encode(), {"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            answers = json.load(response)
    except (OSError, ValueError) as error:  # no connection, too many requests, or not JSON
        raise LookupUnavailable(str(error)) from error
    if (
        not isinstance(answers, list)
        or len(answers) != len(jobs)
        or not all(isinstance(answer, dict) for answer in answers)
    ):
        raise LookupUnavailable("unexpected answer")
    return answers


def _security(isin: str, listings: list[dict]) -> Security | None:
    """One security from its listings, one per exchange."""
    if not listings:
        return None
    # The same letters can be another fund's ticker abroad, so only the US listing of a US
    # security counts.
    us = (x.get("ticker") for x in listings if x.get("exchCode") == "US")
    ticker = next((t for t in us if t), None) if isin.startswith("US") else None
    return Security(listings[0].get("name") or isin, ticker)
