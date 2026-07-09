import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.researcher import run_researcher
from agents.analyst import run_analyst
from agents.verifier import run_verifier, parse_verification_response
from utils.edgar import get_edgar_data

company = "Apple Inc"

research = run_researcher(company, use_rag=True)
print("=== RESEARCH ===")
print(research)
print(f"\n[research length: {len(research)} chars]\n")

analysis = run_analyst(company, research)
print("=== ANALYSIS ===")
print(analysis)
print(f"\n[analysis length: {len(analysis)} chars]\n")

edgar_data = get_edgar_data(company)
raw_verification = run_verifier(company, analysis, edgar_data)
print("=== RAW VERIFICATION OUTPUT ===")
print(raw_verification)

claims = parse_verification_response(raw_verification)
print(f"\n[parsed {len(claims)} claims]")
for c in claims:
    print(c)