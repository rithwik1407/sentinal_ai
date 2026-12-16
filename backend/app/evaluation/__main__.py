"""Run the benchmark from the command line.

    python -m app.evaluation                       # provider from .env (auto)
    python -m app.evaluation --provider rule_based
    python -m app.evaluation --provider gemini --model gemini-2.5-flash
    python -m app.evaluation --scenarios S01 S11
"""

import argparse
import logging
import sys
from pathlib import Path

from app.agent.config import RuntimeConfig
from app.config import Settings
from app.evaluation.runner import run_benchmark, save, to_markdown


def main() -> int:
    p = argparse.ArgumentParser(description="Sentinel benchmark")
    p.add_argument("--provider", choices=["auto", "gemini", "rule_based"])
    p.add_argument("--model")
    p.add_argument("--scenarios", nargs="*")
    p.add_argument("--failure-rate", type=float, help="simulated telemetry failure rate (default from settings)")
    p.add_argument("--output", default=str(Path(__file__).resolve().parents[2] / "evaluation_results"))
    a = p.parse_args()
    logging.basicConfig(level="WARNING")

    settings = Settings()
    cfg = RuntimeConfig.from_settings(settings)
    patch = {}
    if a.provider:
        patch["llm_provider"] = a.provider
    if a.model:
        patch["gemini_model"] = a.model
    if a.failure_rate is not None:
        patch["sim_tool_failure_rate"] = a.failure_rate
    cfg = cfg.model_copy(update=patch)

    def progress(i, n, r):
        status = "pass" if r.investigation_success else "FAIL"
        print(f"[{i:2d}/{n}] {r.scenario_id} {status:4s} expected={r.expected_root_cause:26s} "
              f"predicted={r.predicted_root_cause} outcome={r.outcome}", flush=True)

    run = run_benchmark(settings, cfg, a.scenarios, progress=progress)
    jp, mp = save(run, Path(a.output))
    print()
    print(to_markdown(run))
    print(f"\nSaved {jp} and {mp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
