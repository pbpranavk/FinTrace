"""Run ADK and fail closed: the CLI can return zero despite failed criteria."""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVALSET = ROOT / "earnings_research_agent/evals/golden_set.evalset.json"


def results_pass(output: str, expected: int) -> bool:
    statuses = re.findall(r"Overall Eval Status:\s*(\w+)", output)
    return len(statuses) == expected and all(status == "PASSED" for status in statuses)


def main() -> int:
    expected = len(json.loads(EVALSET.read_text())["eval_cases"])
    result = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "google.adk.cli",
            "eval",
            "earnings_research_agent",
            str(EVALSET),
            "--config_file_path=earnings_research_agent/evals/test_config.json",
            "--print_detailed_results",
        ],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=600,
        check=False,
    )
    print(result.stdout)
    return 0 if result.returncode == 0 and results_pass(result.stdout, expected) else 1


if __name__ == "__main__":
    raise SystemExit(main())
