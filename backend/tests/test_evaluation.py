from app.agent.config import RuntimeConfig
from app.config import Settings
from app.evaluation import runner
from app.evaluation.scenarios import SCENARIOS


def test_dataset_has_twenty_unique_scenarios():
    assert len(SCENARIOS) >= 20
    assert len({s.id for s in SCENARIOS}) == len(SCENARIOS)
    assert {s.expected_outcome for s in SCENARIOS} == {"resolved", "escalated"}


def test_benchmark_reports_every_run_including_failures(monkeypatch):
    real = runner.run_scenario

    def sometimes_crash(sc, settings, cfg, seed):
        if sc.id == "S02":
            raise_in = runner.build_container

            def boom(*a, **k):
                raise RuntimeError("simulated crash")
            monkeypatch.setattr(runner, "build_container", boom)
            try:
                return real(sc, settings, cfg, seed)
            except RuntimeError as exc:
                return runner.ScenarioResult(sc.id, sc.name, sc.expected_root_cause, None, False, False,
                                             sc.expected_outcome, "crashed", False, False, False, 0.0, [], 0, 0, 0, 0,
                                             0, 0, 0, None, None, 0.0, None, error=str(exc))
            finally:
                monkeypatch.setattr(runner, "build_container", raise_in)
        return real(sc, settings, cfg, seed)

    monkeypatch.setattr(runner, "run_scenario", sometimes_crash)
    run = runner.run_benchmark(Settings(gemini_api_key=None),
                               RuntimeConfig(llm_provider="rule_based", sim_tool_failure_rate=0.0),
                               ["S01", "S02", "S18"])
    s = run["summary"]
    assert s["scenarios"] == 3 and len(run["results"]) == 3
    assert s["crashed_runs"] == 1 and s["failed_runs"] >= 1
    assert s["root_cause_accuracy"] < 1.0  # the crash is counted, not dropped
    md = runner.to_markdown(run)
    assert "FAIL" in md and "S02" in md


def test_metrics_fields_present():
    run = runner.run_benchmark(Settings(gemini_api_key=None), RuntimeConfig(llm_provider="rule_based"), ["S11"])
    s = run["summary"]
    for k in ["investigation_success_rate", "root_cause_accuracy", "tool_selection_accuracy",
              "remediation_success_rate", "avg_resolution_seconds", "avg_tool_calls", "total_retries",
              "total_prompt_tokens", "avg_llm_latency_ms", "estimated_cost_usd", "first_diagnosis_accuracy"]:
        assert k in s
