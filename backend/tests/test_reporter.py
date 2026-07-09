from agents.reporter import append_verification_section


def test_verification_section_is_appended_even_when_llm_output_ignores_it() -> None:
    """
    The verification section must be appended in code, not left to the LLM.

    Real testing showed the local LLaMA3 model can ignore the prompt's
    instruction to mention unverified claims, and has even restated an
    unsupported claim as confirmed fact. This test simulates that failure
    mode directly: the fake report text below contains zero mention of
    "unverified", yet append_verification_section must still attach the full
    verification summary at the end, since that is what guarantees the
    caveat reaches the final report regardless of what the model wrote.
    """
    llm_report_text = (
        "================================================\n"
        "DUE DILIGENCE REPORT: Acme Corp\n"
        "================================================\n"
        "Acme Corp is a healthy, well-run company with no concerns.\n"
        "RECOMMENDATION\n--------------\nProceed with investment.\n"
    )
    verification_summary = (
        "VERIFICATION SUMMARY\n"
        "=====================\n"
        "Total claims checked: 2\n"
        "Supported: 1\n"
        "Unsupported: 1\n\n"
        "Unverified claims (not grounded in SEC EDGAR data):\n"
        "- Unverified claim: Acme launched a product in 1999.\n"
    )

    assert "unverified" not in llm_report_text.lower()

    result = append_verification_section(llm_report_text, verification_summary)

    assert result.startswith(llm_report_text)
    assert verification_summary in result
    assert "Unverified claim: Acme launched a product in 1999." in result
