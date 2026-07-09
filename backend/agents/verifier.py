import os
import re
from dataclasses import dataclass
from typing import List

from langchain_ollama import OllamaLLM
from langchain_core.prompts import PromptTemplate
from langchain_core.output_parsers import StrOutputParser

from utils.circuit_breaker import run_chat_with_circuit, is_degraded_chat_response
from utils.trace_logger import trace_agent_step

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
llm = OllamaLLM(model="llama3", base_url=OLLAMA_HOST)

# Canonical claim statuses. Anything the model returns that doesn't normalize
# to one of these is treated as UNSUPPORTED (see parse_verification_response)
# so a malformed model response fails safe instead of silently passing a claim.
SUPPORTED = "supported"
UNSUPPORTED = "unsupported"
NOT_APPLICABLE = "not_applicable"
VALID_STATUSES = {SUPPORTED, UNSUPPORTED, NOT_APPLICABLE}

verifier_prompt = PromptTemplate(
    input_variables=["company_name", "analysis", "edgar_data"],
    template="""
    You are a fact-checking verifier for a financial due diligence pipeline.
    Your only job is to catch claims the analyst made that are NOT grounded in
    the real SEC EDGAR data provided below. Do not re-analyze the company or
    add new opinions — only verify what is already written.

    Company: {company_name}

    ANALYST CLAIMS TO VERIFY:
    {analysis}

    SEC EDGAR DATA (the only authoritative source for numeric/financial facts):
    {edgar_data}

    Steps:
    1. Identify each distinct factual or numeric claim in the analyst text above
       (skip connective/filler wording, focus on assertions of fact).
    2. Classify each claim as exactly one of:
       - supported: the claim's numbers or facts match the EDGAR data above
       - unsupported: the claim is numeric/factual but is NOT found in, or
         contradicts, the EDGAR data above (this includes specific dates,
         people, or events the EDGAR data does not confirm)
       - not_applicable: the claim is qualitative/subjective with no numeric or
         independently-verifiable factual content (e.g. "strong brand
         recognition", "well positioned competitively")

    Output ONLY in this exact format, one block per claim, nothing else before
    or after:

    CLAIM: <the exact claim text>
    STATUS: supported | unsupported | not_applicable
    REASON: <one short sentence explaining the classification>
    ---
    """
)

chain = verifier_prompt | llm | StrOutputParser()


@dataclass
class ClaimVerification:
    """
    Hold one analyst claim and how it was classified against EDGAR data.

    Keeping this as a small record (rather than raw text) lets the summary
    step count statuses and pull out unsupported claims without re-parsing.
    """
    claim: str
    status: str
    reason: str


@dataclass
class VerificationSummary:
    """
    Hold the aggregate result of checking every claim in one analyst output.

    This is what the pipeline actually needs to show: how many claims were
    checked, how many passed, and the exact text of anything that didn't.
    """
    total_claims: int
    supported_count: int
    unsupported_count: int
    not_applicable_count: int
    unsupported_claims: List[str]


def parse_verification_response(raw_response: str) -> List[ClaimVerification]:
    """
    Turn the verifier LLM's raw text into a list of ClaimVerification records.

    Fix applied: the original version split the response on '---' separators,
    but real testing showed LLaMA3 does not reliably print '---' between
    blocks even when the prompt asks for it. When no separator was present,
    the entire response was treated as one block and only the FIRST claim was
    ever extracted (re.search stops at the first match), silently dropping
    every other claim. This version instead finds every CLAIM/STATUS/REASON
    group directly with a single regex pass, independent of any separator,
    so parsing survives inconsistent model formatting.
    """
    pattern = re.compile(
        r"CLAIM:\s*(?P<claim>.+?)\s*"
        r"STATUS:\s*(?P<status>.+?)\s*"
        r"REASON:\s*(?P<reason>.+?)"
        r"(?=\s*CLAIM:|\s*$)",
        re.DOTALL,
    )

    claims: List[ClaimVerification] = []
    for match in pattern.finditer(raw_response.strip()):
        claim_text = match.group("claim").strip()
        reason_text = match.group("reason").strip()

        raw_status = match.group("status").strip().lower()
        raw_status = re.sub(r"[\s-]+", "_", raw_status)
        status = raw_status if raw_status in VALID_STATUSES else UNSUPPORTED

        claims.append(ClaimVerification(claim=claim_text, status=status, reason=reason_text))

    return claims

def summarize_verifications(claims: List[ClaimVerification]) -> VerificationSummary:
    """
    Roll up individual claim verifications into pipeline-level counts.

    The pipeline output needs totals plus the exact unsupported claim text,
    not the full per-claim reasoning, so this reduces the list to that shape.
    """
    unsupported = [c.claim for c in claims if c.status == UNSUPPORTED]
    supported_count = sum(1 for c in claims if c.status == SUPPORTED)
    not_applicable_count = sum(1 for c in claims if c.status == NOT_APPLICABLE)

    return VerificationSummary(
        total_claims=len(claims),
        supported_count=supported_count,
        unsupported_count=len(unsupported),
        not_applicable_count=not_applicable_count,
        unsupported_claims=unsupported,
    )


def format_verification_summary(summary: VerificationSummary) -> str:
    """
    Render a VerificationSummary as the plain-text block the pipeline stores.

    Unsupported claims are spelled out explicitly ("Unverified claim: ...")
    so the final report can surface them instead of silently passing
    ungrounded content through as if it were fact-checked.
    """
    lines = [
        "VERIFICATION SUMMARY",
        "=====================",
        f"Total claims checked: {summary.total_claims}",
        f"Supported: {summary.supported_count}",
        f"Unsupported: {summary.unsupported_count}",
        f"Not applicable (qualitative): {summary.not_applicable_count}",
    ]

    if summary.unsupported_claims:
        lines.append("")
        lines.append("Unverified claims (not grounded in SEC EDGAR data):")
        for claim in summary.unsupported_claims:
            lines.append(f"- Unverified claim: {claim}")

    return "\n".join(lines)


def run_verifier_raw(company_name: str, analysis: str, edgar_data: str) -> str:
    """
    Call the verifier LLM and return its raw response text, unparsed.

    Bug fix: run_verifier() below used to be the only entry point, and it
    always returned format_verification_summary()'s output — a human-
    readable "VERIFICATION SUMMARY" block that structurally never contains
    CLAIM:/STATUS:/REASON: text. The Phase 15 ablation script was calling
    parse_verification_response() on that formatted summary and silently
    getting zero claims back for every verifier-enabled run, regardless of
    company or configuration. This function does the same circuit-breaker-
    wrapped Ollama call and degraded-response check as run_verifier(), but
    stops before formatting, so callers that need the actual CLAIM/STATUS/
    REASON blocks (like run_ablation.py) can parse the real model output.
    run_verifier() is now a thin wrapper around this function.
    """
    print(f"\n[VERIFIER AGENT] Cross-checking claims for: {company_name}")

    def invoke_verifier_chain() -> str:
        """
        Call the local verifier LLaMA3 chain with the analyst claims and EDGAR data.

        Kept as a named function (matching the other agents) so the circuit
        breaker can wrap this exact Ollama call.
        """
        return chain.invoke({
            "company_name": company_name,
            "analysis": analysis,
            "edgar_data": edgar_data,
        })

    raw_response = run_chat_with_circuit(
        operation=invoke_verifier_chain,
        agent_name="Verification",
        company_name=company_name,
    )

    if is_degraded_chat_response(raw_response):
        print("[VERIFIER AGENT] Verification degraded: local model unavailable.")

    return raw_response


@trace_agent_step("verifier")
def run_verifier(company_name: str, analysis: str, edgar_data: str) -> str:
    """
    Run the verifier agent for one company's analyst output.

    This exists because real testing on this pipeline caught the local LLM
    stating claims not grounded in the retrieved SEC EDGAR data (an invented
    product launch date, an ungrounded prior-year revenue figure, a "key
    person dependency" for a founder who had already left). The verifier
    re-checks each claim in the analyst's output against the actual EDGAR
    data and reports which ones aren't backed up, instead of letting
    hallucinated content flow silently into the final report. This wraps
    run_verifier_raw() and additionally parses/formats the result into a
    human-readable summary for production use (pipeline.py).
    """
    raw_response = run_verifier_raw(company_name, analysis, edgar_data)

    if is_degraded_chat_response(raw_response):
        # Pass the circuit breaker's fallback text straight through unparsed.
        # Keeping the marker intact lets the Phase 13 trace logger correctly
        # record this step as "degraded" instead of "success".
        return raw_response

    claims = parse_verification_response(raw_response)
    summary = summarize_verifications(claims)
    output = format_verification_summary(summary)

    print(
        f"[VERIFIER AGENT] Verification complete: "
        f"{summary.supported_count} supported, {summary.unsupported_count} unsupported."
    )
    return output


if __name__ == "__main__":
    test_analysis = """
    Apple Inc generated $391 billion in revenue in fiscal year 2024.
    The company launched its first foldable iPhone in March 2023.
    Apple has strong brand recognition and a loyal customer base.
    Steve Jobs remains a key person dependency for product vision.
    """
    test_edgar_data = """
    === REAL FINANCIAL DATA FROM SEC EDGAR FILINGS ===
    Revenue (period ending 2024-09-28): $391.04B
    Net Income (period ending 2024-09-28): $93.74B
    === END SEC EDGAR DATA ===
    """
    output = run_verifier("Apple Inc", test_analysis, test_edgar_data)
    print("\n--- VERIFICATION OUTPUT ---")
    print(output)
