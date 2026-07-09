# Phase 15 Ablation Evaluation Results

Generated: 2026-07-09T03:12:28.160196+00:00

- Companies evaluated: 10
- Configurations: 4
- Runs per configuration per company: 3
- Total planned runs: 120
- Total recorded runs: 120
- Runs with errors: 0

## Research Question

Which architectural interventions (retrieval augmentation via RAG, a verifier agent) most improve factual grounding when a weak local LLM (LLaMA3 via Ollama) analyzes real SEC filings, given no cloud fallback exists in this system?

**Non-determinism note:** Phase 14 testing found that running the same company through the same configuration twice can produce a different number of extracted claims and different verifier outcomes. Every configuration below was therefore run 3 independent times per company, and the table below reports mean AND standard deviation across those runs — the variance itself is a result worth reporting, not noise to hide.

## Per-Configuration Averages

| Configuration | Successful runs | Mean Supported % (+/- stdev) | Mean Unsupported % (+/- stdev) | Mean Latency s (+/- stdev) |
|---|---|---|---|---|
| (a) No RAG, no verifier | 30 | N/A (no verifier) | N/A (no verifier) | 27.7s +/- 13.6 |
| (b) +RAG only | 30 | N/A (no verifier) | N/A (no verifier) | 47.4s +/- 112.2 |
| (c) +RAG +verifier (full pipeline) | 30 | 35.9% +/- 22.7 | 29.6% +/- 27.7 | 39.3s +/- 20.7 |
| (d) Verifier only, no RAG | 30 | 13.2% +/- 22.6 | 49.8% +/- 29.2 | 37.3s +/- 15.5 |

*Mean +/- sample standard deviation across all companies and all 3 runs per configuration. Supported/unsupported percentages are computed per run, then averaged, so no single company's claim count dominates the result.*

## Key Findings

1. **Verifier reliability limit, independent of missing data:** in config (d) (verifier only, no RAG), 8 of 30 runs (26.7%) still classified at least one claim as "supported" even though no real SEC EDGAR data was available to support anything. It should be structurally impossible to mark anything "supported" in this configuration. This is evidence the verifier agent itself has a reliability limit — it is not simply reflecting the quality of the data it checks against; it can mark a claim as grounded with nothing real to ground it in.

2. **Zero-claim rate (open question):** across configs (c) and (d) combined (rag_and_verifier + verifier_only_no_rag), 12 of 60 runs (20.0%) reported total_claims == 0 — the verifier extracted no claims at all. It is unconfirmed whether this reflects genuinely empty/non-substantive LLM output for those runs, or an occasional parsing miss on unusual model formatting; this evaluation does not distinguish between the two.

3. **Highest-latency outlier:** the single slowest run recorded was Alphabet / (b) +RAG only / run 3 at 638.2s. For that configuration, latency was 47.4s +/- 112.2 INCLUDING this outlier, versus 27.0s +/- 11.7 EXCLUDING it.

## Raw Data Appendix (every individual run)

| Company | Configuration | Run # | Total Claims | Supported | Unsupported | Not Applicable | Latency (s) | Degraded Steps | Error |
|---|---|---|---|---|---|---|---|---|---|
| Alphabet | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 61.785 | - | - |
| Alphabet | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 48.916 | - | - |
| Alphabet | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 55.885 | - | - |
| Alphabet | rag_and_verifier | 1 | 15 | 4 | 2 | 9 | 56.573 | - | - |
| Alphabet | rag_and_verifier | 2 | 10 | 5 | 2 | 3 | 31.405 | - | - |
| Alphabet | rag_and_verifier | 3 | 10 | 3 | 4 | 3 | 30.959 | - | - |
| Alphabet | rag_only | 1 | N/A | N/A | N/A | N/A | 39.871 | - | - |
| Alphabet | rag_only | 2 | N/A | N/A | N/A | N/A | 19.507 | - | - |
| Alphabet | rag_only | 3 | N/A | N/A | N/A | N/A | 638.155 | - | - |
| Alphabet | verifier_only_no_rag | 1 | 10 | 7 | 2 | 1 | 30.36 | - | - |
| Alphabet | verifier_only_no_rag | 2 | 10 | 3 | 4 | 3 | 32.44 | - | - |
| Alphabet | verifier_only_no_rag | 3 | 5 | 0 | 2 | 3 | 28.812 | - | - |
| Amazon.com | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 21.245 | - | - |
| Amazon.com | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 21.727 | - | - |
| Amazon.com | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 20.476 | - | - |
| Amazon.com | rag_and_verifier | 1 | 4 | 3 | 1 | 0 | 28.854 | - | - |
| Amazon.com | rag_and_verifier | 2 | 9 | 4 | 1 | 4 | 37.654 | - | - |
| Amazon.com | rag_and_verifier | 3 | 0 | 0 | 0 | 0 | 34.057 | - | - |
| Amazon.com | rag_only | 1 | N/A | N/A | N/A | N/A | 22.25 | - | - |
| Amazon.com | rag_only | 2 | N/A | N/A | N/A | N/A | 22.303 | - | - |
| Amazon.com | rag_only | 3 | N/A | N/A | N/A | N/A | 22.073 | - | - |
| Amazon.com | verifier_only_no_rag | 1 | 7 | 0 | 6 | 1 | 28.394 | - | - |
| Amazon.com | verifier_only_no_rag | 2 | 0 | 0 | 0 | 0 | 31.439 | - | - |
| Amazon.com | verifier_only_no_rag | 3 | 8 | 0 | 3 | 5 | 36.0 | - | - |
| Apple Inc | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 22.405 | - | - |
| Apple Inc | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 19.76 | - | - |
| Apple Inc | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 21.819 | - | - |
| Apple Inc | rag_and_verifier | 1 | 7 | 5 | 0 | 2 | 28.711 | - | - |
| Apple Inc | rag_and_verifier | 2 | 7 | 0 | 6 | 1 | 30.899 | - | - |
| Apple Inc | rag_and_verifier | 3 | 15 | 2 | 3 | 10 | 35.049 | - | - |
| Apple Inc | rag_only | 1 | N/A | N/A | N/A | N/A | 20.712 | - | - |
| Apple Inc | rag_only | 2 | N/A | N/A | N/A | N/A | 23.151 | - | - |
| Apple Inc | rag_only | 3 | N/A | N/A | N/A | N/A | 22.373 | - | - |
| Apple Inc | verifier_only_no_rag | 1 | 0 | 0 | 0 | 0 | 33.182 | - | - |
| Apple Inc | verifier_only_no_rag | 2 | 13 | 0 | 3 | 10 | 35.557 | - | - |
| Apple Inc | verifier_only_no_rag | 3 | 7 | 1 | 3 | 3 | 28.155 | - | - |
| JPMorgan Chase | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 22.64 | - | - |
| JPMorgan Chase | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 19.92 | - | - |
| JPMorgan Chase | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 20.211 | - | - |
| JPMorgan Chase | rag_and_verifier | 1 | 10 | 3 | 1 | 6 | 33.529 | - | - |
| JPMorgan Chase | rag_and_verifier | 2 | 11 | 4 | 1 | 6 | 32.752 | - | - |
| JPMorgan Chase | rag_and_verifier | 3 | 7 | 1 | 4 | 2 | 33.011 | - | - |
| JPMorgan Chase | rag_only | 1 | N/A | N/A | N/A | N/A | 32.528 | - | - |
| JPMorgan Chase | rag_only | 2 | N/A | N/A | N/A | N/A | 23.03 | - | - |
| JPMorgan Chase | rag_only | 3 | N/A | N/A | N/A | N/A | 20.468 | - | - |
| JPMorgan Chase | verifier_only_no_rag | 1 | 5 | 0 | 5 | 0 | 30.481 | - | - |
| JPMorgan Chase | verifier_only_no_rag | 2 | 20 | 12 | 4 | 4 | 40.521 | - | - |
| JPMorgan Chase | verifier_only_no_rag | 3 | 13 | 8 | 5 | 0 | 32.188 | - | - |
| Meta | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 22.33 | - | - |
| Meta | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 20.576 | - | - |
| Meta | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 21.709 | - | - |
| Meta | rag_and_verifier | 1 | 5 | 0 | 5 | 0 | 28.858 | - | - |
| Meta | rag_and_verifier | 2 | 11 | 6 | 4 | 1 | 34.239 | - | - |
| Meta | rag_and_verifier | 3 | 10 | 3 | 1 | 6 | 38.829 | - | - |
| Meta | rag_only | 1 | N/A | N/A | N/A | N/A | 26.274 | - | - |
| Meta | rag_only | 2 | N/A | N/A | N/A | N/A | 23.112 | - | - |
| Meta | rag_only | 3 | N/A | N/A | N/A | N/A | 21.19 | - | - |
| Meta | verifier_only_no_rag | 1 | 13 | 0 | 3 | 10 | 36.883 | - | - |
| Meta | verifier_only_no_rag | 2 | 0 | 0 | 0 | 0 | 36.659 | - | - |
| Meta | verifier_only_no_rag | 3 | 12 | 1 | 5 | 6 | 32.351 | - | - |
| Microsoft Corporation | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 20.311 | - | - |
| Microsoft Corporation | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 20.556 | - | - |
| Microsoft Corporation | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 20.011 | - | - |
| Microsoft Corporation | rag_and_verifier | 1 | 5 | 3 | 1 | 1 | 30.721 | - | - |
| Microsoft Corporation | rag_and_verifier | 2 | 0 | 0 | 0 | 0 | 33.767 | - | - |
| Microsoft Corporation | rag_and_verifier | 3 | 7 | 4 | 2 | 1 | 27.994 | - | - |
| Microsoft Corporation | rag_only | 1 | N/A | N/A | N/A | N/A | 24.865 | - | - |
| Microsoft Corporation | rag_only | 2 | N/A | N/A | N/A | N/A | 22.852 | - | - |
| Microsoft Corporation | rag_only | 3 | N/A | N/A | N/A | N/A | 21.917 | - | - |
| Microsoft Corporation | verifier_only_no_rag | 1 | 4 | 0 | 1 | 3 | 26.864 | - | - |
| Microsoft Corporation | verifier_only_no_rag | 2 | 14 | 0 | 5 | 9 | 38.541 | - | - |
| Microsoft Corporation | verifier_only_no_rag | 3 | 10 | 0 | 4 | 6 | 31.009 | - | - |
| Netflix | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 21.798 | - | - |
| Netflix | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 21.684 | - | - |
| Netflix | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 18.956 | - | - |
| Netflix | rag_and_verifier | 1 | 9 | 6 | 1 | 2 | 32.828 | - | - |
| Netflix | rag_and_verifier | 2 | 6 | 0 | 3 | 3 | 31.334 | - | - |
| Netflix | rag_and_verifier | 3 | 5 | 3 | 1 | 1 | 27.073 | - | - |
| Netflix | rag_only | 1 | N/A | N/A | N/A | N/A | 22.247 | - | - |
| Netflix | rag_only | 2 | N/A | N/A | N/A | N/A | 20.375 | - | - |
| Netflix | rag_only | 3 | N/A | N/A | N/A | N/A | 21.24 | - | - |
| Netflix | verifier_only_no_rag | 1 | 0 | 0 | 0 | 0 | 32.912 | - | - |
| Netflix | verifier_only_no_rag | 2 | 9 | 0 | 9 | 0 | 28.133 | - | - |
| Netflix | verifier_only_no_rag | 3 | 0 | 0 | 0 | 0 | 28.991 | - | - |
| Nvidia | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 21.077 | - | - |
| Nvidia | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 20.986 | - | - |
| Nvidia | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 21.1 | - | - |
| Nvidia | rag_and_verifier | 1 | 11 | 3 | 2 | 6 | 32.116 | - | - |
| Nvidia | rag_and_verifier | 2 | 0 | 0 | 0 | 0 | 32.419 | - | - |
| Nvidia | rag_and_verifier | 3 | 5 | 0 | 5 | 0 | 28.05 | - | - |
| Nvidia | rag_only | 1 | N/A | N/A | N/A | N/A | 25.582 | - | - |
| Nvidia | rag_only | 2 | N/A | N/A | N/A | N/A | 20.492 | - | - |
| Nvidia | rag_only | 3 | N/A | N/A | N/A | N/A | 21.221 | - | - |
| Nvidia | verifier_only_no_rag | 1 | 6 | 0 | 4 | 2 | 28.927 | - | - |
| Nvidia | verifier_only_no_rag | 2 | 6 | 1 | 4 | 1 | 28.819 | - | - |
| Nvidia | verifier_only_no_rag | 3 | 0 | 0 | 0 | 0 | 38.561 | - | - |
| Tesla Inc | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 54.134 | - | - |
| Tesla Inc | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 56.062 | - | - |
| Tesla Inc | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 47.748 | - | - |
| Tesla Inc | rag_and_verifier | 1 | 10 | 2 | 1 | 7 | 94.198 | - | - |
| Tesla Inc | rag_and_verifier | 2 | 6 | 3 | 2 | 1 | 87.395 | - | - |
| Tesla Inc | rag_and_verifier | 3 | 11 | 4 | 1 | 6 | 111.219 | - | - |
| Tesla Inc | rag_only | 1 | N/A | N/A | N/A | N/A | 65.043 | - | - |
| Tesla Inc | rag_only | 2 | N/A | N/A | N/A | N/A | 56.965 | - | - |
| Tesla Inc | rag_only | 3 | N/A | N/A | N/A | N/A | 53.515 | - | - |
| Tesla Inc | verifier_only_no_rag | 1 | 5 | 0 | 5 | 0 | 75.869 | - | - |
| Tesla Inc | verifier_only_no_rag | 2 | 9 | 0 | 9 | 0 | 91.957 | - | - |
| Tesla Inc | verifier_only_no_rag | 3 | 7 | 2 | 2 | 3 | 75.808 | - | - |
| Walmart | no_rag_no_verifier | 1 | N/A | N/A | N/A | N/A | 21.084 | - | - |
| Walmart | no_rag_no_verifier | 2 | N/A | N/A | N/A | N/A | 23.693 | - | - |
| Walmart | no_rag_no_verifier | 3 | N/A | N/A | N/A | N/A | 20.655 | - | - |
| Walmart | rag_and_verifier | 1 | 0 | 0 | 0 | 0 | 28.683 | - | - |
| Walmart | rag_and_verifier | 2 | 9 | 4 | 2 | 3 | 29.323 | - | - |
| Walmart | rag_and_verifier | 3 | 11 | 4 | 1 | 6 | 37.098 | - | - |
| Walmart | rag_only | 1 | N/A | N/A | N/A | N/A | 23.396 | - | - |
| Walmart | rag_only | 2 | N/A | N/A | N/A | N/A | 20.809 | - | - |
| Walmart | rag_only | 3 | N/A | N/A | N/A | N/A | 23.177 | - | - |
| Walmart | verifier_only_no_rag | 1 | 14 | 0 | 3 | 11 | 31.825 | - | - |
| Walmart | verifier_only_no_rag | 2 | 0 | 0 | 0 | 0 | 34.859 | - | - |
| Walmart | verifier_only_no_rag | 3 | 0 | 0 | 0 | 0 | 33.796 | - | - |

## Limitations

- No retrieval-quality metrics (Recall@k, precision) were measured for the RAG/Chroma layer — this evaluation only measures downstream claim-verification outcomes, not whether the right filing chunks were retrieved in the first place.
- Only one local model was tested (LLaMA3 via Ollama). No architecture search was performed across alternative rerankers, embedding models, or verifier prompt designs.
- Sample size is small: 10 companies x 3 runs per configuration. Given the observed non-determinism, this is not enough data to support strong statistical claims — treat the means and standard deviations above as directional, not conclusive.
- The reporter agent's prose output was not evaluated in this study; Phase 14 found reporter compliance with the verification instruction varies across runs (sometimes correctly flagging an unverified claim inline, sometimes restating it as fact), which this ablation does not measure — it only measures claim-level grounding at the verifier stage, guaranteed downstream by the code-level append regardless of reporter behavior.
