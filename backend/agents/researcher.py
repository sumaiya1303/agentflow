import os
from langchain_ollama import OllamaLLM
from langchain_core.prompts import PromptTemplate
from langchain_core.output_parsers import StrOutputParser
from utils.edgar import get_edgar_data
from utils.circuit_breaker import run_chat_with_circuit
from utils.trace_logger import trace_agent_step

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
llm = OllamaLLM(model="llama3", base_url=OLLAMA_HOST)

research_prompt = PromptTemplate(
    input_variables=["company_name", "edgar_data"],
    template="""
    You are a financial research analyst. Research the following company thoroughly.

    Company: {company_name}

    REAL FINANCIAL DATA (sourced directly from SEC EDGAR filings):
    {edgar_data}

    Using the real financial data above where available, provide the following:
    1. Company Overview (what they do, founded, headquarters)
    2. Business Model (how they make money)
    3. Key Products or Services
    4. Market Position (competitors, market share if known)
    5. Financial Highlights (use the REAL SEC EDGAR numbers above — cite the period)
    6. Recent News or Developments

    IMPORTANT: Where SEC EDGAR data is provided, use those exact figures.
    Do not invent or estimate numbers that are already provided above.
    If SEC data is unavailable, state that clearly and use your best knowledge.
    """
)

chain = research_prompt | llm | StrOutputParser()

@trace_agent_step("researcher")
def run_researcher(company_name: str, use_rag: bool = True) -> str:
    """
    Run the researcher agent for one company.

    The agent receives SEC filing context from the EDGAR utility first so its
    local LLaMA3 response can ground financial claims in retrieved data.
    use_rag defaults to True so existing callers (pipeline.py, main.py) are
    unaffected; Phase 15's ablation script passes use_rag=False to measure
    how much retrieval augmentation actually improves factual grounding.
    """
    print(f"\n[RESEARCHER AGENT] Starting research on: {company_name}")

    if use_rag:
        # Pull real financial data from SEC EDGAR first
        edgar_data = get_edgar_data(company_name)
        print(f"[RESEARCHER AGENT] EDGAR data retrieved")
    else:
        edgar_data = (
            "No SEC EDGAR data available. Rely only on your own knowledge and "
            "clearly note that any financial figures are unverified estimates."
        )
        print(f"[RESEARCHER AGENT] RAG disabled for this run — using LLM memory only")

    def invoke_research_chain() -> str:
        """
        Call the local researcher LLaMA3 chain with prepared EDGAR context.

        Keeping this as a named function lets the circuit breaker run the exact
        Ollama call while still providing a docstring for interview clarity.
        """
        return chain.invoke({
            "company_name": company_name,
            "edgar_data": edgar_data
        })

    output = run_chat_with_circuit(
        operation=invoke_research_chain,
        agent_name="Research analysis",
        company_name=company_name,
    )
    print(f"[RESEARCHER AGENT] Research complete.")
    return output

if __name__ == "__main__":
    output = run_researcher("Microsoft Inc")
    print("\n--- RESEARCH OUTPUT ---")
    print(output)
