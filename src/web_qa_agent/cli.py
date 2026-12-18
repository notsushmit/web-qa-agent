"""Command line: `web-qa-agent run ...` and `web-qa-agent budget`."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

EXIT = {"pass": 0, "fail": 1, "agent_error": 2, "setup_failed": 3}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="web-qa-agent")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run one story against a target")
    run.add_argument("--story", required=True, type=Path)
    run.add_argument("--target", required=True, help="base URL, e.g. http://localhost:8100")
    run.add_argument(
        "--bug-flags",
        default="none",
        help="flags the target was started with; labels the run and cassette",
    )
    run.add_argument("--seed", default="0", help="seed for unique test data")
    run.add_argument("--cassette", type=Path, help="cassette file (default under tests/cassettes)")
    run.add_argument(
        "--reset",
        action="store_true",
        help="reset buggy-shop first (needs TEST_HOOKS=1 on the target)",
    )
    run.add_argument("--headed", action="store_true")

    commands.add_parser("budget", help="show today's remaining LLM requests per chain entry")

    check = commands.add_parser(
        "check-replay", help="replay recorded runs and require identical verdicts and steps"
    )
    check.add_argument("--target", required=True)
    check.add_argument("--dir", required=True, type=Path, help="e.g. tests/cassettes/buggy_shop")
    check.add_argument("--bug-flags", default="none", help="only recordings made with these flags")
    check.add_argument("--reset", action="store_true")

    compiler = commands.add_parser("compile", help="compile passing runs into Playwright tests")
    source = compiler.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", type=Path, help="a run folder or a *.recorded.json")
    source.add_argument(
        "--all",
        action="store_true",
        help="every passing recording in tests/cassettes, one per story",
    )
    compiler.add_argument("--target", help="target URL (default per target)")
    compiler.add_argument(
        "--target-flags",
        default="none",
        help="flags the running target has; other recordings are skipped",
    )
    compiler.add_argument(
        "--no-verify",
        action="store_true",
        help="generate only; nothing is accepted into tests/compiled",
    )

    suite = commands.add_parser("suite", help="plan, run and judge a whole suite as one graph")
    suite.add_argument("--target", required=True)
    suite.add_argument("--stories", required=True, help="e.g. stories/buggy_shop")
    suite.add_argument("--mode", choices=["fast", "explore", "both"], default="fast")
    suite.add_argument("--workers", type=int, default=3)
    suite.add_argument("--bug-flags", default="none", help="flags the target was started with")
    suite.add_argument("--only", default="", help="comma-separated story ids")
    suite.add_argument("--seed", default="0")
    suite.add_argument("--reset", action="store_true", help="reset buggy-shop once at the start")
    suite.add_argument("--resume", type=Path, help="continue a run folder from its checkpoint")
    suite.add_argument("--run-dir", type=Path, help="folder for a new run (default under runs/)")
    suite.add_argument(
        "--faults", type=Path, help="inject the faults in this spec (e.g. faults/chaos.toml)"
    )
    suite.add_argument(
        "--cassettes", type=Path, help="folder for this run's cassettes (default: by flags)"
    )
    suite.add_argument(
        "--baseline",
        help="URL of a build without the change under test, or 'none' "
        "(default: the target's baseline_url in config/targets.toml)",
    )
    suite.add_argument(
        "--save-expected",
        type=Path,
        help="write what this run concluded (verdicts, reproductions, judge)",
    )
    suite.add_argument(
        "--check", type=Path, help="fail unless the run concludes exactly what this file recorded"
    )

    judge_eval = commands.add_parser("judge-eval", help="judge accuracy on tests/fixtures/judge")
    judge_eval.add_argument("--entry", help="only this judge chain entry, e.g. flash-3.8")
    judge_eval.add_argument(
        "--retries",
        type=int,
        default=0,
        help="per case, wait out this many outages (503, timeout) with backoff while quota is left",
    )

    fixture_baselines = commands.add_parser(
        "baseline-fixtures",
        help="replay each failed judge fixture once on a baseline build (no LLM)",
    )
    fixture_baselines.add_argument("--baseline", default="http://localhost:8101")
    fixture_baselines.add_argument(
        "--target", default="http://localhost:8100", help="running with --flags (fingerprints)"
    )
    fixture_baselines.add_argument("--flags", required=True, help="the target's bug flags")
    fixture_baselines.add_argument(
        "--again", action="store_true", help="replace baselines already recorded"
    )

    audit = commands.add_parser(
        "audit-compiled", help="judge each compiled test's source run; store it in sidecars"
    )
    audit.add_argument("--entry", help="only this judge chain entry, e.g. flash-3.8")

    heals = commands.add_parser("apply-heals", help="update a compiled test from its heals.json")
    heals.add_argument("heals_file", type=Path)
    heals.add_argument("--dry-run", action="store_true", help="show the diff only")

    evaluation = commands.add_parser(
        "heal-eval", help="run compiled tests against cosmetic and bug flags (no LLM)"
    )
    evaluation.add_argument("--target", default="http://localhost:8100")

    resumed = commands.add_parser(
        "audit-resume", help="check a killed-then-resumed run repeated no finished work"
    )
    resumed.add_argument("run_dir", type=Path)
    resumed.add_argument("--hits", type=Path, help="the resumed run's WEB_QA_CASSETTE_LOG")

    evaluation_cmd = commands.add_parser("eval", help="evaluation campaign (docs/eval-method.md)")
    steps = evaluation_cmd.add_subparsers(dest="eval_command", required=True)
    eval_plan = steps.add_parser("plan", help="build the campaign from the ground truth")
    eval_plan.add_argument("--id", default=None, help="campaign id (default: main, or pilot)")
    eval_plan.add_argument("--pilot", action="store_true", help="the small pilot campaign")
    eval_plan.add_argument("--repeats", type=int)
    eval_plan.add_argument("--out", type=Path)
    eval_run = steps.add_parser("run", help="run (or resume) the campaign within today's budget")
    eval_run.add_argument("--campaign", type=Path, default=Path("eval/campaign.json"))
    eval_run.add_argument("--mode", choices=["record", "live"], default="record")
    eval_run.add_argument("--only", default="", help="comma-separated run ids")
    eval_report = steps.add_parser("report", help="compute every metric and write the report")
    eval_report.add_argument("--campaign", type=Path, default=Path("eval/campaign.json"))
    eval_report.add_argument("--out", type=Path, help="default docs/eval-results.md")
    eval_gate = steps.add_parser("gate", help="replay recorded runs and check eval/thresholds.toml")
    eval_gate.add_argument("--campaign", type=Path, default=Path("eval/pilot.json"))
    eval_gate.add_argument("--skip-heal", action="store_true", help="skip the zero-LLM heal runs")
    eval_export = steps.add_parser("export-cases", help="copy judge cases into the labelled set")
    eval_export.add_argument("--campaign", type=Path, default=Path("eval/campaign.json"))
    eval_export.add_argument("cases", nargs="+", help="<run>/<flow> ids from judge_cases.jsonl")

    chaos = commands.add_parser(
        "chaos", help="replay the suite clean and with each fault spec; print the recovery table"
    )
    chaos.add_argument("--expected", type=Path, required=True, help="the recorded conclusions")
    chaos.add_argument("--spec", type=Path, action="append", required=True)
    chaos.add_argument("suite_args", nargs=argparse.REMAINDER, help="-- then the suite arguments")

    gc = commands.add_parser(
        "cassette-gc",
        help="drop cassette entries a run did not use (run it with WEB_QA_CASSETTE_LOG set)",
    )
    gc.add_argument("--log", required=True, type=Path, help="the WEB_QA_CASSETTE_LOG file")
    gc.add_argument("--dry-run", action="store_true")
    gc.add_argument("cassettes", nargs="+", type=Path)

    listing = commands.add_parser("recorded-flags", help="flag sets that have recordings")
    listing.add_argument("--dir", required=True, type=Path)
    args = parser.parse_args(argv)

    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True))  # keys stay in this process's environment only

    if args.command == "budget":
        from web_qa_agent.llm.client import describe_budget
        from web_qa_agent.llm.config import load_config
        from web_qa_agent.llm.ledger import Ledger

        ledger = Ledger()
        print(f"quota day (Pacific): {ledger.snapshot()['day']}")
        for row in describe_budget(ledger, load_config()):
            print(
                f"{row['entry']:16} {row['model']:24} used {row['used']:5}  "
                f"remaining {row['remaining']:5} of {row['rpd']}"
            )
        return 0

    if args.command == "eval":
        return eval_command(args)

    if args.command == "chaos":
        from web_qa_agent.faults.chaos import main as chaos_main

        suite_args = args.suite_args[1:] if args.suite_args[:1] == ["--"] else args.suite_args
        return chaos_main(suite_args, args.expected, args.spec)

    if args.command == "audit-resume":
        import json

        from web_qa_agent.graph.resume_audit import audit

        report = audit(args.run_dir, args.hits)
        print(json.dumps(report, indent=1))
        return 1 if report["problems"] else 0

    if args.command == "cassette-gc":
        from web_qa_agent.llm.cassette import collect_garbage, read_log

        log = read_log(args.log)
        if not log:
            print(f"{args.log} is empty or missing: nothing was used, refusing to prune")
            return 2
        for cassette in args.cassettes:
            kept, removed = collect_garbage(cassette, log, write=not args.dry_run)
            verb = "would remove" if args.dry_run else "removed"
            print(f"{cassette}: kept {kept}, {verb} {removed}")
            if kept == 0 and not args.dry_run:
                cassette.unlink()
                print(f"{cassette}: nothing used, deleted")
        return 0

    if args.command == "recorded-flags":
        import json

        found = {json.loads(p.read_text())["bug_flags"] for p in args.dir.glob("*.recorded.json")}
        print(" ".join(sorted(found)))
        return 0

    if args.command == "check-replay":
        return check_replay(args)

    if args.command == "compile":
        return compile_command(args)

    if args.command == "suite":
        from web_qa_agent.faults import load_spec
        from web_qa_agent.graph.suite import run_suite
        from web_qa_agent.worker.runner import reset_target
        from web_qa_agent.worker.settings import target_settings

        baseline = args.baseline
        if baseline is None:
            baseline = target_settings(Path(args.stories).name).get("baseline_url", "")
        baseline = "" if baseline.lower() == "none" else baseline
        for url in filter(None, (args.target, baseline) if args.reset else ()):
            if not reset_target(url):
                print(f"reset failed for {url}: start it with TEST_HOOKS=1", file=sys.stderr)
                return 2
        print(f"LLM mode: {os.environ.get('LLM_MODE', 'replay')}")
        print(f"baseline: {baseline or 'none'}")
        summary, run_dir = asyncio.run(
            run_suite(
                args.target,
                args.stories,
                args.mode,
                args.workers,
                args.bug_flags,
                args.seed,
                args.only,
                args.resume or args.run_dir,
                baseline_url=baseline,
                faults=load_spec(args.faults) if args.faults else None,
                cassette_dir=args.cassettes,
            )
        )
        print(f"run dir: {run_dir}")
        print(f"mode {summary['mode']}, {summary['flows']} flows: {summary['verdicts']}")
        print(
            f"LLM calls: {summary['llm']['calls']} ({summary['llm']['models']}), "
            f"{summary['seconds']} s"
        )
        from web_qa_agent.graph.expected import differences, save

        if args.save_expected:
            save(summary, args.save_expected)
            print(f"saved conclusions to {args.save_expected}")
        if args.check:
            problems = differences(summary, args.check)
            for problem in problems:
                print(f"DIFFERENT {problem}")
            print("same as recorded" if not problems else f"{len(problems)} differences")
            return 1 if problems else 0
        return 0

    if args.command == "judge-eval":
        from web_qa_agent.graph.judge_eval import main as judge_eval

        return judge_eval(args.entry, args.retries)

    if args.command == "baseline-fixtures":
        from web_qa_agent.graph.judge_eval import add_baselines

        return add_baselines(args.baseline, args.target, args.flags, args.again)

    if args.command == "audit-compiled":
        from web_qa_agent.graph.audit import main as audit_compiled

        return audit_compiled(args.entry)

    if args.command == "heal-eval":
        import json

        from web_qa_agent.heal.evaluate import evaluate

        report = evaluate(args.target)
        for story, row in sorted(report["cells"].items()):
            print(story, {flags: cell["class"] for flags, cell in row.items()})
        print("LLM requests during evaluation:", report["llm_requests_during_eval"])
        print(json.dumps(report["thresholds"]))
        return 0

    if args.command == "apply-heals":
        from web_qa_agent.heal.apply import apply_heals

        diff, notes = apply_heals(args.heals_file, write=not args.dry_run)
        print(diff or "no changes")
        for note in notes:
            print(note)
        return 0

    from web_qa_agent.worker.runner import reset_target, run_story

    if args.reset and not reset_target(args.target):
        print("reset failed: start the target with TEST_HOOKS=1", file=sys.stderr)
        return 2
    print(f"LLM mode: {os.environ.get('LLM_MODE', 'replay')}")
    result, run_dir = asyncio.run(
        run_story(
            args.story,
            args.target,
            args.bug_flags,
            args.seed,
            cassette=args.cassette,
            headed=args.headed,
        )
    )
    print(f"run dir: {run_dir}")
    print(f"verdict: {result.verdict} ({result.reason})")
    if result.evidence:
        print(f"evidence: {result.evidence.get('message', '')[:300]}")
    return EXIT[result.verdict]


def compile_command(args) -> int:
    from web_qa_agent.compile import NotCompilable, compile_source, load_source
    from web_qa_agent.compile.source import pick_for_all, recorded_runs

    if args.all:
        paths, skipped = pick_for_all(recorded_runs())
        for line in skipped:
            print(f"skip {line}")
    else:
        paths = [args.run]
    wanted = args.target_flags.upper().replace(" ", "")
    failures = 0
    for path in paths:
        try:
            source = load_source(path)
        except NotCompilable as problem:
            print(f"refused: {problem}")
            failures += 1
            continue
        if source.story.target == "buggy_shop" and source.bug_flags != wanted:
            print(f"skip {path.name}: recorded with {source.bug_flags}, target has {wanted}")
            continue
        try:
            result = compile_source(source, args.target, verify=not args.no_verify)
        except NotCompilable as problem:
            print(f"refused {path.name}: {problem}")
            failures += 1
            continue
        if result.accepted:
            times = ", ".join(f"{t:.1f}s" for t in result.runtimes)
            print(f"accepted {result.test_path} (5/5 passed: {times})")
        else:
            failures += 1
            print(f"not accepted {source.story.id}: {result.reason}")
        for line in result.log:
            print(f"  {line}")
    return 1 if failures else 0


def eval_command(args) -> int:
    import json

    if args.eval_command == "plan":
        from web_qa_agent.eval.plan import build, describe, write

        campaign_id = args.id or ("pilot" if args.pilot else "main")
        campaign = build(campaign_id, args.repeats, args.pilot)
        out = args.out or Path("eval") / ("pilot.json" if args.pilot else "campaign.json")
        write(campaign, out)
        print(describe(campaign))
        print(f"wrote {out}")
        return 0
    if args.eval_command == "run":
        from web_qa_agent.eval.run import main as run_main

        only = [x for x in args.only.split(",") if x] or None
        return run_main(args.campaign, args.mode, only)
    if args.eval_command == "report":
        from web_qa_agent.eval.report import main as report_main

        campaign = json.loads(args.campaign.read_text())
        default = "eval-results.md" if campaign["id"] == "main" else f"eval-{campaign['id']}.md"
        return report_main(args.campaign, args.out or Path("docs") / default)
    if args.eval_command == "gate":
        from web_qa_agent.eval.gate import main as gate_main

        return gate_main(args.campaign, heal=not args.skip_heal)
    if args.eval_command == "export-cases":
        from web_qa_agent.eval.export import export

        for path in export(json.loads(args.campaign.read_text()), args.cases):
            print(f"wrote {path}")
        return 0
    return 2


def check_replay(args) -> int:
    """Replay every recording for one flag set; differences from the recording fail."""
    import difflib
    import json

    from web_qa_agent.llm import build_client
    from web_qa_agent.worker.prompt import prompt_version
    from web_qa_agent.worker.runner import replay_view, reset_target, run_story

    wanted = args.bug_flags.upper().replace(" ", "")
    recordings = [
        (path, json.loads(path.read_text())) for path in sorted(args.dir.glob("*.recorded.json"))
    ]
    recordings = [(p, r) for p, r in recordings if r["bug_flags"].upper() == wanted]
    if not recordings:
        print(f"no recordings in {args.dir} for bug flags {wanted}", file=sys.stderr)
        return 2
    failures = 0
    for path, recorded in recordings:
        if args.reset and not reset_target(args.target):
            print("reset failed: start the target with TEST_HOOKS=1", file=sys.stderr)
            return 2
        cassette = path.with_name(path.name.replace(".recorded.json", ".json"))
        version = recorded.get("prompt_version", "1")  # older recordings carry no version
        prompt_version.set(version)
        result, run_dir = asyncio.run(
            run_story(
                Path(recorded["story"]),
                args.target,
                recorded["bug_flags"],
                recorded["seed"],
                llm=build_client("replay", cassette),
            )
        )
        replayed = {
            "story": recorded["story"],
            "bug_flags": recorded["bug_flags"],
            "seed": recorded["seed"],
            **({"prompt_version": version} if "prompt_version" in recorded else {}),
            **replay_view(result),
        }
        if replayed == recorded:
            print(f"same as recorded: {path.name} ({result.verdict}, {len(result.steps)} steps)")
            continue
        failures += 1
        print(f"DIFFERENT from recording: {path.name} (run dir {run_dir})")
        diff = difflib.unified_diff(
            json.dumps(recorded, indent=1).splitlines(),
            json.dumps(replayed, indent=1).splitlines(),
            "recorded",
            "replayed",
            n=2,
            lineterm="",
        )
        print("\n".join(list(diff)[:60]))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
