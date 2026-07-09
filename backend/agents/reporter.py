from langchain_ollama import OllamaLLM
from langchain_core.prompts import PromptTemplate
from langchain_core.output_parsers import StrOutputParser
from utils.circuit_breaker import run_chat_with_circuit
from utils.trace_logger import trace_agent_step

import os
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
llm = OllamaLLM(model="llama3", base_url=OLLAMA_HOST)

reporter_prompt = PromptTemplate(
    input_variables=["company_name", "research", "analysis", "verification_summary"],
    template="""
    You are a professional due diligence report writer for institutional investors.
    Using the research and analysis provided, write a complete due diligence report.

    Company: {company_name}
    Research: {research}
    Analysis: {analysis}

    AUTOMATED FACT-CHECK RESULT (verifier agent cross-checked the analysis
    above against real SEC EDGAR data):
    {verification_summary}

    If the fact-check above lists any unverified claims, you MUST note this
    explicitly in the report (e.g. in RISK ANALYSIS or as a caveat) rather
    than repeating those claims as confirmed fact or omitting the caveat.

    Write the report in this exact structure:

    ================================================
    DUE DILIGENCE REPORT: {company_name}
    ================================================

    EXECUTIVE SUMMARY
    -----------------
    [2-3 sentence summary of the company and overall investment risk posture]

    COMPANY OVERVIEW
    ----------------
    [Key facts: what they do, business model, market position]

    FINANCIAL ASSESSMENT
    --------------------
    [Revenue, profitability, debt, liquidity summary]

    RISK ANALYSIS
    -------------
    [All identified risks by category with severity noted]

    COMPETITIVE POSITION
    --------------------
    [Advantages and vulnerabilities]

    OVERALL RISK RATING: [LOW / MEDIUM / HIGH / CRITICAL]
    ------------------------------------------------------
    [Justification paragraph]

    RECOMMENDATION
    --------------
    [Proceed with investment / Proceed with caution / Do not proceed]
    [One paragraph rationale]

    ================================================
    END OF REPORT
    ================================================

    Write professionally. Be direct. Avoid vague language.
    """
)

chain = reporter_prompt | llm | StrOutputParser()


def append_verification_section(report_text: str, verification_text: str) -> str:
    """
    Append the verifier's fact-check result to a generated report, in code.

    The prompt above only asks the model to mention unverified claims as a
    soft instruction. Real testing showed the local LLaMA3 model can ignore
    that instruction entirely, and has even restated an unsupported claim as
    confirmed fact. Appending the verification text here in code — after the
    model has already produced its output — guarantees the verification
    result is visible in the final report regardless of what the model wrote.
    """
    return f"{report_text}\n\nVERIFICATION\n------------\n{verification_text}"


@trace_agent_step("reporter")
def run_reporter(company_name: str, research: str, analysis: str, verification_summary: str = "") -> str:
    """
    Run the reporter agent for one company.

    The reporter converts prior agent output into a report, and the circuit
    wrapper keeps the pipeline from crashing during local Ollama outages.
    verification_summary carries the Phase 14 verifier agent's fact-check
    result; it is passed into the prompt as a soft signal AND unconditionally
    appended to the returned text via append_verification_section, so the
    caveat is guaranteed to appear even if the model ignores the prompt.
    """
    print(f"\n[REPORTER AGENT] Writing due diligence report for: {company_name}")

    verification_text = verification_summary or "No verification data available."

    def invoke_reporter_chain() -> str:
        """
        Call the local reporter LLaMA3 chain with research, analysis, and the
        verifier's fact-check summary.

        The circuit breaker wraps this exact Ollama call so report generation
        can degrade cleanly if the local model is temporarily unavailable.
        """
        return chain.invoke({
            "company_name": company_name,
            "research": research,
            "analysis": analysis,
            "verification_summary": verification_text,
        })

    output = run_chat_with_circuit(
        operation=invoke_reporter_chain,
        agent_name="Report",
        company_name=company_name,
    )

    report_with_verification = append_verification_section(output, verification_text)
    print(f"[REPORTER AGENT] Report complete.")
    return report_with_verification

if __name__ == "__main__":
    test_research = "Apple Inc makes iPhones and services. Revenue $380B annually."
    test_analysis = "Low risk. Strong cash position. Market leader. Minor regulatory exposure."
    test_verification = "VERIFICATION SUMMARY\n=====================\nTotal claims checked: 2\nSupported: 2\nUnsupported: 0"
    output = run_reporter("Apple Inc", test_research, test_analysis, test_verification)
    print("\n--- REPORT OUTPUT ---")
    print(output)
