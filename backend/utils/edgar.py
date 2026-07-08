import httpx
from typing import Optional
from utils.vector_store import get_cached_filing_summary, store_filing_summary

HEADERS = {
    "User-Agent": "AgentFlow financial-research@agentflow.local",
    "Accept-Encoding": "gzip, deflate",
}

BASE_URL = "https://data.sec.gov"

# Hardcoded CIKs for common companies — instant lookup, no search needed
KNOWN_CIKS = {
    "apple": "0000320193",
    "apple inc": "0000320193",
    "microsoft": "0000789019",
    "microsoft corporation": "0000789019",
    "amazon": "0001018724",
    "amazon.com": "0001018724",
    "tesla": "0001318605",
    "tesla inc": "0001318605",
    "google": "0001652044",
    "alphabet": "0001652044",
    "meta": "0001326801",
    "facebook": "0001326801",
    "netflix": "0001065280",
    "nvidia": "0001045810",
    "jpmorgan": "0000019617",
    "jpmorgan chase": "0000019617",
    "jp morgan chase": "0000019617",
    "goldman sachs": "0000886982",
    "coca cola": "0000021344",
    "coca-cola": "0000021344",
    "johnson & johnson": "0000200406",
    "walmart": "0000104169",
    "visa": "0001403161",
    "mastercard": "0001141391",
    "berkshire hathaway": "0001067983",
    "exxon": "0000034088",
    "chevron": "0000093410",
    "pfizer": "0000078003",
    "stripe": None,  # Private company — not on SEC
    "openai": None,  # Private company — not on SEC
}

def search_company_cik(company_name: str) -> Optional[str]:
    """
    Look up a company's CIK from a local list or SEC EDGAR.

    The CIK is the stable identifier needed to fetch official company facts,
    and the local known-company path avoids unnecessary SEC calls.
    """
    # Check known CIKs first
    key = company_name.lower().strip()
    if key in KNOWN_CIKS:
        cik = KNOWN_CIKS[key]
        if cik is None:
            print(f"[EDGAR] {company_name} is a known private company — no SEC data")
            return None
        print(f"[EDGAR] Found CIK from known list: {cik}")
        return cik

    # Fall back to EDGAR company search
    try:
        url = f"https://efts.sec.gov/LATEST/search-index?q=%22{company_name}%22&forms=10-K"
        response = httpx.get(url, headers=HEADERS, timeout=10)
        if response.status_code == 200:
            data = response.json()
            hits = data.get("hits", {}).get("hits", [])
            if hits:
                cik = hits[0].get("_source", {}).get("entity_id", None)
                if cik:
                    return str(cik).zfill(10)
    except Exception as e:
        print(f"[EDGAR] Search API failed: {e}")

    # Last resort — try company tickers endpoint
    try:
        url = "https://www.sec.gov/files/company_tickers.json"
        response = httpx.get(url, headers=HEADERS, timeout=10)
        if response.status_code == 200:
            tickers = response.json()
            for entry in tickers.values():
                if company_name.lower() in entry.get("title", "").lower():
                    cik = str(entry.get("cik_str", "")).zfill(10)
                    print(f"[EDGAR] Found CIK via tickers: {cik}")
                    return cik
    except Exception as e:
        print(f"[EDGAR] Tickers lookup failed: {e}")

    return None

def get_company_facts(cik: str) -> Optional[dict]:
    """
    Pull all financial facts for a company using its CIK.

    These raw SEC facts are the official source used to build the filing
    summary that the researcher agent can cite.
    """
    try:
        url = f"{BASE_URL}/api/xbrl/companyfacts/CIK{cik}.json"
        response = httpx.get(url, headers=HEADERS, timeout=15)
        if response.status_code == 200:
            return response.json()
        return None
    except Exception as e:
        print(f"[EDGAR] Company facts fetch failed: {e}")
        return None

def extract_financial_summary(facts: dict) -> dict:
    """
    Extract key financial metrics from raw SEC EDGAR facts.

    Fix applied: previously this picked the first matching tag name and 
    stopped, even if an older tag had data and a newer tag (used in more 
    recent filings) had more current data. Now it pools ALL matching 
    entries across every candidate tag, then picks the single most 
    recent one overall. This was caught in real testing on Apple: 
    revenue was pulled from the old 'Revenues' tag (2018) while every 
    other metric came from 2025 tags, producing an internally 
    inconsistent report.
    """
    summary = {}

    def get_latest_across_tags(us_gaap: dict, tag_names: list) -> dict | None:
        """
        Find the newest annual SEC value across several possible US-GAAP tags.

        Companies use different XBRL tag names over time, so pooling tags keeps
        the summary current instead of accidentally selecting an older metric.
        """
        def filing_period(entry: dict) -> str:
            """
            Return the period end date used to sort SEC fact entries.

            SEC facts include an "end" date, and sorting by that date lets the
            extractor choose the newest available annual filing metric.
            """
            return entry.get("end", "")

        pooled = []
        for key in tag_names:
            if key in us_gaap:
                units = us_gaap[key].get("units", {}).get("USD", [])
                annual = [u for u in units if u.get("form") == "10-K"]
                pooled.extend(annual)
        if not pooled:
            return None
        latest = sorted(pooled, key=filing_period)[-1]
        return {"value": latest.get("val"), "period": latest.get("end")}

    try:
        us_gaap = facts.get("facts", {}).get("us-gaap", {})

        revenue = get_latest_across_tags(
            us_gaap,
            ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"]
        )
        if revenue:
            summary["revenue"] = revenue

        net_income = get_latest_across_tags(us_gaap, ["NetIncomeLoss", "ProfitLoss"])
        if net_income:
            summary["net_income"] = net_income

        total_assets = get_latest_across_tags(us_gaap, ["Assets"])
        if total_assets:
            summary["total_assets"] = total_assets

        long_term_debt = get_latest_across_tags(
            us_gaap, ["LongTermDebt", "LongTermDebtNoncurrent"]
        )
        if long_term_debt:
            summary["long_term_debt"] = long_term_debt

        operating_income = get_latest_across_tags(us_gaap, ["OperatingIncomeLoss"])
        if operating_income:
            summary["operating_income"] = operating_income

    except Exception as e:
        print(f"[EDGAR] Extraction failed: {e}")

    return summary

def format_financial_summary(summary: dict) -> str:
    """
    Convert extracted SEC metrics into readable prompt text.

    The researcher agent needs plain-language financial context, so this turns
    raw numeric facts into a compact citation-friendly block.
    """
    if not summary:
        return "No SEC EDGAR financial data available for this company."

    def fmt(val):
        """
        Format a raw dollar value into millions or billions.

        Human-scale units make the prompt easier for the local LLM to read and
        reduce the chance of mistakes with long numeric strings.
        """
        if val is None:
            return "N/A"
        billions = val / 1_000_000_000
        if billions >= 1:
            return f"${billions:.2f}B"
        millions = val / 1_000_000
        return f"${millions:.2f}M"

    lines = ["=== REAL FINANCIAL DATA FROM SEC EDGAR FILINGS ==="]

    if "revenue" in summary:
        r = summary["revenue"]
        lines.append(f"Revenue (period ending {r['period']}): {fmt(r['value'])}")

    if "net_income" in summary:
        n = summary["net_income"]
        lines.append(f"Net Income (period ending {n['period']}): {fmt(n['value'])}")

    if "operating_income" in summary:
        o = summary["operating_income"]
        lines.append(f"Operating Income (period ending {o['period']}): {fmt(o['value'])}")

    if "total_assets" in summary:
        a = summary["total_assets"]
        lines.append(f"Total Assets (period ending {a['period']}): {fmt(a['value'])}")

    if "long_term_debt" in summary:
        d = summary["long_term_debt"]
        lines.append(f"Long Term Debt (period ending {d['period']}): {fmt(d['value'])}")

    lines.append("=== END SEC EDGAR DATA ===")
    return "\n".join(lines)

def get_edgar_data(company_name: str) -> str:
    """
    Return formatted SEC EDGAR data for a company.

    The function checks local Chroma first so repeat researcher queries can use
    prior filing context before falling back to live SEC EDGAR fetches.
    """
    print(f"[EDGAR] Fetching real financial data for: {company_name}")

    cached = get_cached_filing_summary(company_name)
    if cached:
        print("[EDGAR] Using cached filing summary from local Chroma")
        return cached

    cik = search_company_cik(company_name)
    if not cik:
        return f"No SEC EDGAR data found for {company_name}. Company may be private or non-US listed."

    cached = get_cached_filing_summary(company_name, cik)
    if cached:
        print("[EDGAR] Using cached filing summary from local Chroma")
        return cached

    facts = get_company_facts(cik)
    if not facts:
        return f"SEC EDGAR CIK found ({cik}) but financial facts unavailable."

    summary = extract_financial_summary(facts)
    formatted = format_financial_summary(summary)
    store_filing_summary(company_name, cik, formatted)

    print(f"[EDGAR] Data retrieved successfully")
    return formatted
