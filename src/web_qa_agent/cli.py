"""Command line: `web-qa-agent run ...` and `web-qa-agent budget`."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

EXIT = {"pass": 0, "fail": 1, "agent_error": 2}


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
    args = parser.parse_args(argv)

    from dotenv import load_dotenv

    load_dotenv()  # keys stay in the environment of this process only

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


if __name__ == "__main__":
    sys.exit(main())
