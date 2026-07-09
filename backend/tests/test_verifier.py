from agents.verifier import (
    ClaimVerification,
    parse_verification_response,
    summarize_verifications,
)


def test_claim_matching_edgar_data_is_classified_supported() -> None:
    """
    A claim the verifier LLM marks as matching EDGAR data should parse as "supported".

    This is the baseline case a fact-checker must get right: numbers that are
    actually backed by the retrieved filing data should not get flagged.
    """
    raw_response = """
    CLAIM: Apple Inc generated $391.04B in revenue in fiscal year 2024.
    STATUS: supported
    REASON: Matches the revenue figure in the provided EDGAR data exactly.
    ---
    """

    claims = parse_verification_response(raw_response)

    assert len(claims) == 1
    assert claims[0].status == "supported"
    assert "391.04B" in claims[0].claim


def test_claim_contradicting_edgar_data_is_classified_unsupported() -> None:
    """
    A claim the verifier LLM marks as absent from or contradicting EDGAR data
    should parse as "unsupported".

    This is the failure mode Phase 14 exists to catch: an invented figure or
    event (e.g. a product launch date) that the local LLM stated from memory
    rather than from the retrieved SEC EDGAR data.
    """
    raw_response = """
    CLAIM: Apple launched its first foldable iPhone in March 2023.
    STATUS: unsupported
    REASON: No such product or date appears anywhere in the provided EDGAR data.
    ---
    """

    claims = parse_verification_response(raw_response)

    assert len(claims) == 1
    assert claims[0].status == "unsupported"
    assert "foldable iPhone" in claims[0].claim


def test_qualitative_claim_is_classified_not_applicable() -> None:
    """
    A purely qualitative claim with no numeric content should parse as
    "not_applicable" rather than being forced into supported/unsupported.

    EDGAR filings have nothing to confirm or deny about "strong brand
    recognition", so it would be misleading to flag it as unsupported.
    """
    raw_response = """
    CLAIM: Apple has strong brand recognition and a loyal customer base.
    STATUS: not_applicable
    REASON: Qualitative claim with no numeric or independently verifiable content.
    ---
    """

    claims = parse_verification_response(raw_response)

    assert len(claims) == 1
    assert claims[0].status == "not_applicable"


def test_summary_correctly_counts_supported_and_unsupported_across_mixed_claims() -> None:
    """
    summarize_verifications should tally a mixed batch of claims correctly
    and surface the exact text of every unsupported claim.

    The final report relies on these counts and the unsupported claim list
    to show "Unverified claim: ..." instead of hiding hallucinated content.
    """
    claims = [
        ClaimVerification(claim="Revenue was $391.04B in FY2024.", status="supported", reason="matches EDGAR"),
        ClaimVerification(claim="Net income was $93.74B in FY2024.", status="supported", reason="matches EDGAR"),
        ClaimVerification(claim="Launched a foldable iPhone in March 2023.", status="unsupported", reason="not in EDGAR data"),
        ClaimVerification(claim="Steve Jobs is a key person dependency today.", status="unsupported", reason="Jobs is not a current employee per available data"),
        ClaimVerification(claim="Has strong brand recognition.", status="not_applicable", reason="qualitative"),
    ]

    summary = summarize_verifications(claims)

    assert summary.total_claims == 5
    assert summary.supported_count == 2
    assert summary.unsupported_count == 2
    assert summary.not_applicable_count == 1
    assert summary.unsupported_claims == [
        "Launched a foldable iPhone in March 2023.",
        "Steve Jobs is a key person dependency today.",
    ]
