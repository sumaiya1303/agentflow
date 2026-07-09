from typing import TypedDict
from langgraph.graph import StateGraph, END
from agents.researcher import run_researcher
from agents.analyst import run_analyst
from agents.verifier import run_verifier
from agents.reporter import run_reporter
from utils.edgar import get_edgar_data
from utils.trace_logger import start_pipeline_run

# Define the state that flows between all agents
class AgentState(TypedDict):
    company_name: str
    research: str
    analysis: str
    verification: str
    report: str

# Each function below is one node in the graph

def research_node(state: AgentState) -> AgentState:
    research = run_researcher(state["company_name"])
    return {**state, "research": research}

def analysis_node(state: AgentState) -> AgentState:
    analysis = run_analyst(state["company_name"], state["research"])
    return {**state, "analysis": analysis}

def verifier_node(state: AgentState) -> AgentState:
    """
    Cross-check the analyst's claims against SEC EDGAR data before reporting.

    EDGAR data is re-fetched here (rather than threaded through state) the
    same way run_researcher fetches it directly; get_edgar_data checks the
    local Chroma cache first, so this does not repeat a live SEC call.
    """
    edgar_data = get_edgar_data(state["company_name"])
    verification = run_verifier(state["company_name"], state["analysis"], edgar_data)
    return {**state, "verification": verification}

def report_node(state: AgentState) -> AgentState:
    report = run_reporter(
        state["company_name"],
        state["research"],
        state["analysis"],
        state["verification"]
    )
    return {**state, "report": report}

# Build the graph
def build_pipeline():
    graph = StateGraph(AgentState)

    # Add the four agent nodes
    graph.add_node("researcher", research_node)
    graph.add_node("analyst", analysis_node)
    graph.add_node("verifier", verifier_node)
    graph.add_node("reporter", report_node)

    # Define the flow: researcher -> analyst -> verifier -> reporter -> END
    graph.set_entry_point("researcher")
    graph.add_edge("researcher", "analyst")
    graph.add_edge("analyst", "verifier")
    graph.add_edge("verifier", "reporter")
    graph.add_edge("reporter", END)

    return graph.compile()

def run_pipeline(company_name: str) -> dict:
    """
    Run the full researcher -> analyst -> verifier -> reporter pipeline for one company.

    The pipeline.invoke() call is wrapped in start_pipeline_run() so that all
    four agents' Phase 13 trace rows share one run_id, letting one user
    request be reconstructed as a single sequence later.
    """
    print(f"\n[PIPELINE] Starting full due diligence for: {company_name}")
    pipeline = build_pipeline()

    initial_state = {
        "company_name": company_name,
        "research": "",
        "analysis": "",
        "verification": "",
        "report": ""
    }

    with start_pipeline_run(company_name):
        result = pipeline.invoke(initial_state)
    print(f"\n[PIPELINE] Complete.")
    return result

if __name__ == "__main__":
    result = run_pipeline("Microsoft")
    print("\n--- FINAL REPORT ---")
    print(result["report"])