"""
Phase 15 ablation evaluation: measures how RAG (SEC EDGAR retrieval) and the
verifier agent each affect factual grounding in the pipeline's local LLaMA3
output. Run directly with: python eval/run_ablation.py (from backend/).
"""
import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Make backend/ importable (agents.*, utils.*) regardless of the current
# working directory this script is launched from, since it lives one level
# deeper than the other backend scripts that rely on cwd being on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.researcher import run_researcher
from agents.analyst import run_analyst
from agents.verifier import run_verifier_raw, parse_verification_response, summarize_verifications
from utils.edgar import get_edgar_data
from utils.circuit_breaker import is_degraded_chat_response
from utils.trace_logger import start_pipeline_run

EVAL_DIR = Path(__file__).resolve().parent
COMPANIES_PATH = EVAL_DIR / "test_companies.json"
RESULTS_JSON_PATH = EVAL_DIR / "ablation_results.json"
RESULTS_MD_PATH = EVAL_DIR / "RESULTS.md"

RUNS_PER_CONFIG = 3

NO_EDGAR_DATA_PLACEHOLDER = (
    "No SEC EDGAR data available for this evaluation run (RAG disabled). "
    "Treat all financial figures as unverifiable against retrieved data."
)

# Four ablation configurations. use_rag controls whether run_researcher (and,
# for the verifier, the EDGAR data it checks claims against) uses real SEC
# EDGAR data or a blank placeholder. use_verifier controls whether the
# verifier step runs at all. The reporter agent is intentionally excluded
# from every configuration below: it only turns research/analysis/
# verification text into prose and does not change the claim counts this
# evaluation measures, so running it would only add local LLM latency
# without adding measurement signal.
CONFIGS = [
    {
        "key": "no_rag_no_verifier",
        "label": "(a) No RAG, no verifier",
        "use_rag": False,
        "use_verifier": False,
    },
    {
        "key": "rag_only",
        "label": "(b) +RAG only",
        "use_rag": True,
        "use_verifier": False,
    },
    {
        "key": "rag_and_verifier",
        "label": "(c) +RAG +verifier (full pipeline)",
        "use_rag": True,
        "use_verifier": True,
    },
    {
        "key": "verifier_only_no_rag",
        "label": "(d) Verifier only, no RAG",
        "use_rag": False,
        "use_verifier": True,
    },
]


def parse_args() -> argparse.Namespace:
    """
    Parse command-line overrides for a smaller pilot run.

    Both flags default to the full evaluation size (all companies in
    test_companies.json, RUNS_PER_CONFIG runs each) so running the script
    with no arguments behaves exactly as before. Passing smaller values lets
    you sanity-check the pipeline end-to-end in minutes instead of hours
    before committing to the full run, e.g. --companies 3 --runs 2.
    """
    parser = argparse.ArgumentParser(description="Phase 15 RAG/verifier ablation evaluation")
    parser.add_argument(
        "--companies", type=int, default=10,
        help="Evaluate only the first N companies from test_companies.json (default: 10, the full list)",
    )
    parser.add_argument(
        "--runs", type=int, default=RUNS_PER_CONFIG,
        help=f"Number of repeated runs per configuration per company (default: {RUNS_PER_CONFIG})",
    )
    return parser.parse_args()


def load_companies() -> list:
    """
    Load the list of companies to evaluate from test_companies.json.

    Keeping the company list in its own JSON file (rather than hardcoded in
    this script) makes it easy to swap in a different evaluation set without
    touching the ablation logic itself.
    """
    with open(COMPANIES_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data["companies"]


class ResultsStore:
    """
    Persist ablation run records to JSON incrementally, so an interrupted
    evaluation can resume instead of re-running everything from scratch.

    With 10 companies x 4 configs x 3 runs x real local LLM latency, a full
    evaluation can run for hours. Writing (and atomically replacing) the
    results file after every single run means killing the script at any
    point loses at most the one run in flight, not the whole session.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.records = []
        self.completed_keys = set()
        self._load()

    def _load(self) -> None:
        """
        Load any previously saved run records from disk, if present.

        This is what makes resuming possible: a (company, config, run_number)
        triplet already present in the file is skipped instead of being
        executed again.
        """
        if self.path.exists():
            with open(self.path, "r", encoding="utf-8") as f:
                self.records = json.load(f)
            for record in self.records:
                self.completed_keys.add(
                    (record["company"], record["config"], record["run_number"])
                )
            print(f"[RESUME] Loaded {len(self.records)} previously completed runs from {self.path}")

    def is_done(self, company: str, config_key: str, run_number: int) -> bool:
        """
        Report whether a specific run has already been recorded.

        The main loop checks this before doing any work so a resumed
        evaluation never re-runs a local LLM call it already paid for.
        """
        return (company, config_key, run_number) in self.completed_keys

    def add(self, record: dict) -> None:
        """
        Append one run record and immediately persist the full results file.

        Saving after every run (instead of batching writes) is what keeps
        the resume behavior correct no matter when the process is killed.
        """
        self.records.append(record)
        self.completed_keys.add((record["company"], record["config"], record["run_number"]))
        self._save()

    def _save(self) -> None:
        """
        Atomically overwrite the results JSON file with the current records.

        Writing to a temp file first and renaming it into place avoids ever
        leaving a truncated or corrupt JSON file behind if the process is
        interrupted mid-write.
        """
        tmp_path = self.path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self.records, f, indent=2)
        os.replace(tmp_path, self.path)


def run_single_configuration(company: str, config: dict) -> dict:
    """
    Run researcher -> analyst -> [verifier] once for one company under one
    ablation configuration, and measure claim-verification counts + latency.

    Each call is fully independent (fresh researcher + analyst output, not
    reused across configs or runs) because Phase 14 testing found the
    pipeline itself is non-deterministic — the same company run twice can
    produce different claims and verifier outcomes. Averaging requires
    genuinely repeated end-to-end runs, not a cached partial result reused
    across configurations.
    """
    started = time.perf_counter()
    degraded_steps = []

    with start_pipeline_run(f"ablation:{company}:{config['key']}"):
        research = run_researcher(company, use_rag=config["use_rag"])
        if is_degraded_chat_response(research):
            degraded_steps.append("researcher")

        analysis = run_analyst(company, research)
        if is_degraded_chat_response(analysis):
            degraded_steps.append("analyst")

        total_claims = None
        supported_count = None
        unsupported_count = None
        not_applicable_count = None

        if config["use_verifier"]:
            if config["use_rag"]:
                edgar_data_for_verifier = get_edgar_data(company)
            else:
                edgar_data_for_verifier = NO_EDGAR_DATA_PLACEHOLDER

            verification_text = run_verifier_raw(company, analysis, edgar_data_for_verifier)
            if is_degraded_chat_response(verification_text):
                degraded_steps.append("verifier")
                claims = []
            else:
                claims = parse_verification_response(verification_text)

            summary = summarize_verifications(claims)
            total_claims = summary.total_claims
            supported_count = summary.supported_count
            unsupported_count = summary.unsupported_count
            not_applicable_count = summary.not_applicable_count

    latency_seconds = round(time.perf_counter() - started, 3)

    return {
        "total_claims": total_claims,
        "supported_count": supported_count,
        "unsupported_count": unsupported_count,
        "not_applicable_count": not_applicable_count,
        "latency_seconds": latency_seconds,
        "degraded_steps": degraded_steps,
    }


def run_one(company: str, config: dict, run_number: int, store: ResultsStore) -> None:
    """
    Execute (or record the failure of) exactly one ablation run.

    Wrapping run_single_configuration in a try/except means one bad run
    (an unexpected exception, not the already-handled circuit-breaker
    degradation) doesn't abort the entire multi-hour evaluation — it's
    recorded with an error field and the batch continues.
    """
    print(f"[RUN] {company} | {config['label']} | run {run_number}/{RUNS_PER_CONFIG}")

    record = {
        "company": company,
        "config": config["key"],
        "run_number": run_number,
        "total_claims": None,
        "supported_count": None,
        "unsupported_count": None,
        "not_applicable_count": None,
        "latency_seconds": None,
        "degraded_steps": [],
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "error": None,
    }

    try:
        result = run_single_configuration(company, config)
        record.update(result)
        print(
            f"       -> claims={result['total_claims']} "
            f"supported={result['supported_count']} "
            f"unsupported={result['unsupported_count']} "
            f"latency={result['latency_seconds']}s "
            f"degraded={result['degraded_steps'] or 'none'}"
        )
    except Exception as error:
        record["error"] = str(error)
        print(f"       -> ERROR: {error}")

    store.add(record)


def mean_stdev(values: list) -> tuple:
    """
    Compute the mean and sample standard deviation of a list of numbers.

    Returns (0.0, 0.0) for an empty list, and a stdev of 0.0 for a single
    value, since statistics.stdev requires at least two data points and this
    evaluation needs a value to print either way.
    """
    if not values:
        return 0.0, 0.0
    mean_value = statistics.mean(values)
    stdev_value = statistics.stdev(values) if len(values) > 1 else 0.0
    return mean_value, stdev_value


def build_config_summary(records: list, config: dict) -> dict:
    """
    Aggregate every successful run for one configuration into mean/stdev stats.

    Supported/unsupported percentages are computed per run (not pooled claim
    counts) so one company with an unusually high claim count doesn't
    dominate the average across companies.
    """
    config_records = [
        r for r in records
        if r["config"] == config["key"] and r["error"] is None and r["latency_seconds"] is not None
    ]
    latencies = [r["latency_seconds"] for r in config_records]

    supported_pcts = []
    unsupported_pcts = []
    if config["use_verifier"]:
        for r in config_records:
            total = r["total_claims"]
            if total:
                supported_pcts.append(100 * r["supported_count"] / total)
                unsupported_pcts.append(100 * r["unsupported_count"] / total)

    latency_mean, latency_std = mean_stdev(latencies)
    supported_mean, supported_std = mean_stdev(supported_pcts)
    unsupported_mean, unsupported_std = mean_stdev(unsupported_pcts)

    return {
        "n_runs": len(config_records),
        "n_claim_runs": len(supported_pcts),
        "latency_mean": latency_mean,
        "latency_std": latency_std,
        "supported_pct_mean": supported_mean,
        "supported_pct_std": supported_std,
        "unsupported_pct_mean": unsupported_mean,
        "unsupported_pct_std": unsupported_std,
    }


def build_key_findings(records: list) -> dict:
    """
    Compute the three specific data points shown in the Key Findings section.

    Kept separate from the markdown rendering so the actual numbers (false
    positives in the no-RAG verifier config, zero-claim runs, the latency
    outlier) can be reasoned about and unit-tested as plain data, independent
    of formatting.
    """
    valid_records = [r for r in records if r["error"] is None]

    # 1. Config (d) runs that reported at least one "supported" claim despite
    # no real EDGAR data being available to support anything.
    config_d_records = [
        r for r in valid_records
        if r["config"] == "verifier_only_no_rag" and r["total_claims"] is not None
    ]
    config_d_total = len(config_d_records)
    config_d_false_positives = [r for r in config_d_records if r["supported_count"] > 0]
    config_d_false_positive_count = len(config_d_false_positives)
    config_d_false_positive_pct = (
        100 * config_d_false_positive_count / config_d_total if config_d_total else 0.0
    )

    # 2. Verifier-enabled runs (configs c + d) that extracted zero claims.
    verifier_enabled_records = [
        r for r in valid_records
        if r["config"] in ("rag_and_verifier", "verifier_only_no_rag")
        and r["total_claims"] is not None
    ]
    verifier_enabled_total = len(verifier_enabled_records)
    zero_claim_runs = [r for r in verifier_enabled_records if r["total_claims"] == 0]
    zero_claim_count = len(zero_claim_runs)
    zero_claim_pct = (
        100 * zero_claim_count / verifier_enabled_total if verifier_enabled_total else 0.0
    )

    # 3. The single highest-latency run, and its configuration's latency
    # mean/stdev computed both with and without that one run.
    timed_records = [r for r in valid_records if r["latency_seconds"] is not None]
    highest_latency_run = max(timed_records, key=lambda r: r["latency_seconds"]) if timed_records else None

    outlier_config_label = None
    latency_with_outlier = (0.0, 0.0)
    latency_without_outlier = (0.0, 0.0)
    if highest_latency_run is not None:
        outlier_config_key = highest_latency_run["config"]
        outlier_config_label = next(
            (c["label"] for c in CONFIGS if c["key"] == outlier_config_key), outlier_config_key
        )
        # Compare by identity (`is not`), not by value, so two runs that
        # happen to share the exact max latency don't both get dropped.
        same_config_records = [r for r in timed_records if r["config"] == outlier_config_key]
        latency_with_outlier = mean_stdev([r["latency_seconds"] for r in same_config_records])
        without_outlier_records = [r for r in same_config_records if r is not highest_latency_run]
        latency_without_outlier = mean_stdev([r["latency_seconds"] for r in without_outlier_records])

    return {
        "config_d_total": config_d_total,
        "config_d_false_positive_count": config_d_false_positive_count,
        "config_d_false_positive_pct": config_d_false_positive_pct,
        "verifier_enabled_total": verifier_enabled_total,
        "zero_claim_count": zero_claim_count,
        "zero_claim_pct": zero_claim_pct,
        "highest_latency_run": highest_latency_run,
        "outlier_config_label": outlier_config_label,
        "latency_with_outlier": latency_with_outlier,
        "latency_without_outlier": latency_without_outlier,
    }


def render_key_findings_section(records: list) -> list:
    """
    Render the "Key Findings" markdown section from build_key_findings' output.

    These three findings were specifically called out for the report because
    they're about the evaluation harness's own measurements (verifier
    reliability, zero-claim runs, a latency outlier's effect on the mean) —
    not conclusions the per-configuration averages table already states.
    """
    findings = build_key_findings(records)
    lines = ["## Key Findings", ""]

    lines.append(
        f"1. **Verifier reliability limit, independent of missing data:** in "
        f"config (d) (verifier only, no RAG), {findings['config_d_false_positive_count']} "
        f"of {findings['config_d_total']} runs "
        f"({findings['config_d_false_positive_pct']:.1f}%) still classified at least "
        f"one claim as \"supported\" even though no real SEC EDGAR data was available "
        f"to support anything. It should be structurally impossible to mark anything "
        f"\"supported\" in this configuration. This is evidence the verifier agent "
        f"itself has a reliability limit — it is not simply reflecting the quality of "
        f"the data it checks against; it can mark a claim as grounded with nothing "
        f"real to ground it in."
    )
    lines.append("")

    lines.append(
        f"2. **Zero-claim rate (open question):** across configs (c) and (d) "
        f"combined (rag_and_verifier + verifier_only_no_rag), "
        f"{findings['zero_claim_count']} of {findings['verifier_enabled_total']} runs "
        f"({findings['zero_claim_pct']:.1f}%) reported total_claims == 0 — the "
        f"verifier extracted no claims at all. It is unconfirmed whether this "
        f"reflects genuinely empty/non-substantive LLM output for those runs, or an "
        f"occasional parsing miss on unusual model formatting; this evaluation does "
        f"not distinguish between the two."
    )
    lines.append("")

    if findings["highest_latency_run"] is not None:
        r = findings["highest_latency_run"]
        with_mean, with_std = findings["latency_with_outlier"]
        without_mean, without_std = findings["latency_without_outlier"]
        lines.append(
            f"3. **Highest-latency outlier:** the single slowest run recorded was "
            f"{r['company']} / {findings['outlier_config_label']} / run "
            f"{r['run_number']} at {r['latency_seconds']:.1f}s. For that "
            f"configuration, latency was {with_mean:.1f}s +/- {with_std:.1f} "
            f"INCLUDING this outlier, versus {without_mean:.1f}s +/- {without_std:.1f} "
            f"EXCLUDING it."
        )
    else:
        lines.append("3. **Highest-latency outlier:** no successful timed runs were recorded.")
    lines.append("")

    return lines


def write_results_markdown(records: list, companies: list) -> None:
    """
    Render RESULTS.md: per-configuration averages (mean +/- stdev), key
    findings computed from the raw records, a raw per-run data appendix, and
    a limitations section.

    Standard deviation is shown alongside every mean because Phase 14 found
    the pipeline itself is non-deterministic — the spread across the 3 runs
    per configuration is a real finding here, not noise to average away.
    """
    total_planned = len(companies) * len(CONFIGS) * RUNS_PER_CONFIG
    error_count = sum(1 for r in records if r["error"])

    lines = []
    lines.append("# Phase 15 Ablation Evaluation Results")
    lines.append("")
    lines.append(f"Generated: {datetime.now(timezone.utc).isoformat()}")
    lines.append("")
    lines.append(f"- Companies evaluated: {len(companies)}")
    lines.append(f"- Configurations: {len(CONFIGS)}")
    lines.append(f"- Runs per configuration per company: {RUNS_PER_CONFIG}")
    lines.append(f"- Total planned runs: {total_planned}")
    lines.append(f"- Total recorded runs: {len(records)}")
    lines.append(f"- Runs with errors: {error_count}")
    lines.append("")
    lines.append("## Research Question")
    lines.append("")
    lines.append(
        "Which architectural interventions (retrieval augmentation via RAG, "
        "a verifier agent) most improve factual grounding when a weak local "
        "LLM (LLaMA3 via Ollama) analyzes real SEC filings, given no cloud "
        "fallback exists in this system?"
    )
    lines.append("")
    lines.append(
        "**Non-determinism note:** Phase 14 testing found that running the "
        "same company through the same configuration twice can produce a "
        "different number of extracted claims and different verifier "
        "outcomes. Every configuration below was therefore run "
        f"{RUNS_PER_CONFIG} independent times per company, and the table "
        "below reports mean AND standard deviation across those runs — the "
        "variance itself is a result worth reporting, not noise to hide."
    )
    lines.append("")
    lines.append("## Per-Configuration Averages")
    lines.append("")
    lines.append(
        "| Configuration | Successful runs | Mean Supported % (+/- stdev) | "
        "Mean Unsupported % (+/- stdev) | Mean Latency s (+/- stdev) |"
    )
    lines.append("|---|---|---|---|---|")
    for config in CONFIGS:
        summary = build_config_summary(records, config)
        if config["use_verifier"] and summary["n_claim_runs"] > 0:
            supported_cell = f"{summary['supported_pct_mean']:.1f}% +/- {summary['supported_pct_std']:.1f}"
            unsupported_cell = f"{summary['unsupported_pct_mean']:.1f}% +/- {summary['unsupported_pct_std']:.1f}"
        else:
            supported_cell = "N/A (no verifier)"
            unsupported_cell = "N/A (no verifier)"
        latency_cell = f"{summary['latency_mean']:.1f}s +/- {summary['latency_std']:.1f}"
        lines.append(
            f"| {config['label']} | {summary['n_runs']} | {supported_cell} | "
            f"{unsupported_cell} | {latency_cell} |"
        )
    lines.append("")
    lines.append(
        f"*Mean +/- sample standard deviation across all companies and all "
        f"{RUNS_PER_CONFIG} runs per configuration. Supported/unsupported "
        "percentages are computed per run, then averaged, so no single "
        "company's claim count dominates the result.*"
    )
    lines.append("")
    lines.extend(render_key_findings_section(records))
    lines.append("## Raw Data Appendix (every individual run)")
    lines.append("")
    lines.append(
        "| Company | Configuration | Run # | Total Claims | Supported | "
        "Unsupported | Not Applicable | Latency (s) | Degraded Steps | Error |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|")

    def cell(value):
        """Render a possibly-None field as N/A for the markdown table."""
        return "N/A" if value is None else value

    for r in sorted(records, key=lambda r: (r["company"], r["config"], r["run_number"])):
        degraded = ", ".join(r["degraded_steps"]) if r["degraded_steps"] else "-"
        error = r["error"] if r["error"] else "-"
        lines.append(
            f"| {r['company']} | {r['config']} | {r['run_number']} | "
            f"{cell(r['total_claims'])} | {cell(r['supported_count'])} | "
            f"{cell(r['unsupported_count'])} | {cell(r['not_applicable_count'])} | "
            f"{cell(r['latency_seconds'])} | {degraded} | {error} |"
        )
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    lines.append(
        "- No retrieval-quality metrics (Recall@k, precision) were measured "
        "for the RAG/Chroma layer — this evaluation only measures downstream "
        "claim-verification outcomes, not whether the right filing chunks "
        "were retrieved in the first place."
    )
    lines.append(
        "- Only one local model was tested (LLaMA3 via Ollama). No "
        "architecture search was performed across alternative rerankers, "
        "embedding models, or verifier prompt designs."
    )
    lines.append(
        f"- Sample size is small: {len(companies)} companies x "
        f"{RUNS_PER_CONFIG} runs per configuration. Given the observed "
        "non-determinism, this is not enough data to support strong "
        "statistical claims — treat the means and standard deviations above "
        "as directional, not conclusive."
    )
    lines.append(
        "- The reporter agent's prose output was not evaluated in this "
        "study; Phase 14 found reporter compliance with the verification "
        "instruction varies across runs (sometimes correctly flagging an "
        "unverified claim inline, sometimes restating it as fact), which "
        "this ablation does not measure — it only measures claim-level "
        "grounding at the verifier stage, guaranteed downstream by the "
        "code-level append regardless of reporter behavior."
    )
    lines.append("")

    with open(RESULTS_MD_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"\n[DONE] Wrote {RESULTS_MD_PATH}")


def main() -> None:
    """
    Run every (company, configuration, run number) combination once, skipping
    any that are already recorded in ablation_results.json, then write
    RESULTS.md from the full accumulated set of records.

    --companies and --runs (parsed via parse_args) let this be invoked as a
    fast pilot run over a subset of companies/runs instead of the full
    evaluation; RUNS_PER_CONFIG is overridden globally for the invocation so
    every function that reads it (run_one's progress log, the markdown
    writer's text) reflects the requested run count consistently.
    """
    global RUNS_PER_CONFIG
    args = parse_args()
    RUNS_PER_CONFIG = args.runs

    all_companies = load_companies()
    companies = all_companies[: args.companies]
    if len(companies) < len(all_companies):
        print(f"[PILOT] Evaluating {len(companies)} of {len(all_companies)} available companies")
    if RUNS_PER_CONFIG != 3:
        print(f"[PILOT] Using {RUNS_PER_CONFIG} runs per configuration (default is 3)")

    store = ResultsStore(RESULTS_JSON_PATH)

    total_runs = len(companies) * len(CONFIGS) * RUNS_PER_CONFIG
    done = 0
    started = time.perf_counter()

    for company in companies:
        for config in CONFIGS:
            for run_number in range(1, RUNS_PER_CONFIG + 1):
                done += 1
                if store.is_done(company, config["key"], run_number):
                    print(f"[{done}/{total_runs}] SKIP (already recorded): "
                          f"{company} | {config['label']} | run {run_number}")
                    continue
                print(f"[{done}/{total_runs}]", end=" ")
                run_one(company, config, run_number, store)

    elapsed_minutes = (time.perf_counter() - started) / 60
    print(f"\n[DONE] {len(store.records)} total records. This session took {elapsed_minutes:.1f} minutes.")

    write_results_markdown(store.records, companies)


if __name__ == "__main__":
    main()
