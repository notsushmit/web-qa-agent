"""Judge accuracy on the labelled set in tests/fixtures/judge (one folder per case)."""

import asyncio
import json
from pathlib import Path

from web_qa_agent.files import read_finished
from web_qa_agent.graph.judge import judge
from web_qa_agent.llm import CassetteMiss, LLMAgentError, build_client
from web_qa_agent.llm.config import ROOT, load_config
from web_qa_agent.worker.story import Flow, load_story

FIXTURES = ROOT / "tests" / "fixtures" / "judge"
CASSETTES = ROOT / "tests" / "cassettes" / "judge"


def judge_config(entry: str | None):
    """The judge chain, or exactly one of its entries (no spill, for per-model accuracy); an
    entry named here is used even if it is opt-in."""
    config = load_config().for_role("judge", opt_in=(entry,) if entry else None)
    if entry is None:
        return config
    chosen = [e for e in config.chain if e.name == entry]
    if not chosen:
        raise SystemExit(f"no judge chain entry named {entry}")
    return config.model_copy(update={"chain": chosen})


def cases(root: Path = FIXTURES) -> list[Path]:
    return sorted(p for p in root.iterdir() if (p / "label.json").exists())


def story_for(verdict: dict):
    matches = sorted((ROOT / "stories").glob(f"*/{verdict['story']}-*.yaml"))
    return load_story(matches[0])


def outage(llm, error: Exception) -> bool:
    """A failure worth waiting out: the provider was down or slow, and quota is left.
    Never recorded as a judgement; the case stays not_judged if retries run out."""
    if llm.mode == "replay" or llm.ledger is None or isinstance(error, CassetteMiss):
        return False
    left = any(llm.ledger.remaining(e.name, e.rpd) > 0 for e in llm.config.chain)
    return left and "invalid output" not in str(error)


async def judge_with_retries(llm, args: tuple, retries: int, first_wait: float) -> dict:
    for attempt in range(retries + 1):
        try:
            return await judge(llm, *args)
        except (LLMAgentError, CassetteMiss) as error:
            if attempt == retries or not outage(llm, error):
                raise
            pause = min(first_wait * 2**attempt, 600.0)
            print(f"  outage ({str(error)[:120]}); retrying in {pause:.0f}s", flush=True)
            await asyncio.sleep(pause)
    raise AssertionError("unreachable")


async def evaluate(
    root: Path = FIXTURES,
    llm=None,
    entry: str | None = None,
    retries: int = 0,
    first_wait: float = 60.0,
) -> dict:
    name = f"fixtures-{entry}.json" if entry else "fixtures.json"
    # fresh=False: a retried evaluation reuses the cases it already recorded.
    llm = llm or build_client(
        cassette_path=CASSETTES / name, config=judge_config(entry), fresh=False
    )
    rows = []
    for case in cases(root):
        label = json.loads((case / "label.json").read_text())
        verdict = json.loads((case / "verdict.json").read_text())
        flow = Flow(**verdict["flow"]) if verdict.get("flow") else None
        reproduction = read_finished(case / "repro" / "reproduction.json", ("result",))
        # A suspect case (exported from a campaign) is judged at the suspect stage.
        stage = label.get("stage", "first")
        outcome = verdict | (
            {"verdict": "suspect", "suspect": label.get("suspect", [])}
            if stage == "suspect"
            else {}
        )
        try:
            result = await judge_with_retries(
                llm,
                (story_for(verdict), flow, case, outcome, reproduction, stage),
                retries,
                first_wait,
            )
        except (LLMAgentError, CassetteMiss) as error:
            result = {
                "label": "not_judged",
                "judge_label": None,
                "model": None,
                "reason": str(error)[:200],
                "overrides": [],
            }
        rows.append(
            {
                "case": case.name,
                "expected": label["expected"],
                **result,
                # Auto-labelled cases may accept several labels (docs/eval-method.md).
                "correct": result["label"] in label.get("accept", [label["expected"]]),
            }
        )
    correct = sum(r["correct"] for r in rows)
    return {
        "cases": len(rows),
        "correct": correct,
        "rows": rows,
        "llm": llm.summary(),
        "accuracy": round(correct / len(rows), 3) if rows else None,
    }


def add_baselines(baseline_url: str, target_url: str, flags: str, again: bool = False) -> int:
    """For each failed fixture recorded with `flags`: rebuild its reproduction script, run it
    once on the target (running with those flags) to record locator fingerprints, then once on
    the baseline, and store the baseline result in reproduction.json. No model calls. The
    target's three reproduction runs are kept as they were recorded."""
    from web_qa_agent.files import write_json
    from web_qa_agent.graph.reproduce import baseline_check, baseline_line, build_script, run_once

    wanted = flags.upper().replace(",", "+")

    async def one(case: Path) -> dict:
        path = case / "repro" / "reproduction.json"
        saved = read_finished(path, ("result",))
        if "baseline" in saved and not again:
            return saved
        script, point = build_script(case)
        if point != saved.get("point"):
            raise SystemExit(f"{case.name}: rebuilt failure point {point} != {saved.get('point')}")
        saved["script"] = script.relative_to(case).as_posix()
        record = await run_once(script, target_url, "record", heal="record")
        saved["fingerprint_run"] = record
        saved["baseline"] = await baseline_check(case, saved, baseline_url)
        write_json(path, saved)
        return saved

    for case in cases():
        verdict = json.loads((case / "verdict.json").read_text())
        if verdict["verdict"] == "pass" or verdict["bug_flags"].upper() != wanted:
            continue
        if read_finished(case / "repro" / "reproduction.json", ("result",)) is None:
            print(f"{case.name:30} no reproduction")
            continue
        saved = asyncio.run(one(case))
        print(f"{case.name:30} {saved['result']:13} {baseline_line(saved) or saved['baseline']}")
    return 0


def confusion(rows: list[dict]) -> str:
    labels = [
        "real_bug",
        "flaky",
        "agent_error",
        "story_ambiguous",
        "pre_existing",
        "supported_pass",
        "unsupported_pass",
        "unconfirmed",
    ]
    used = [x for x in labels if any(r["expected"] == x or r["label"] == x for r in rows)]
    lines = ["| expected \\ got | " + " | ".join(used) + " |", "|---" * (len(used) + 1) + "|"]
    for expected in used:
        if not any(r["expected"] == expected for r in rows):
            continue
        counts = [
            sum(r["expected"] == expected and r["label"] == got for r in rows) for got in used
        ]
        lines.append(f"| {expected} | " + " | ".join(str(c) if c else "." for c in counts) + " |")
    return "\n".join(lines)


def main(entry: str | None = None, retries: int = 0) -> int:
    report = asyncio.run(evaluate(entry=entry, retries=retries))
    out = ROOT / "runs" / "judge-eval"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{entry or 'chain'}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    for row in report["rows"]:
        mark = "ok " if row["correct"] else "NO "
        print(
            f"{mark} {row['case']:30} expected {row['expected']:17} got {row['label']:17} "
            f"(judge said {row['judge_label']}; {row.get('model')})"
            + ("; baseline_healed" if row.get("baseline_healed") else "")
        )
    print(f"judge accuracy: {report['correct']}/{report['cases']}; calls {report['llm']['calls']}")
    print(confusion(report["rows"]))
    return 0
