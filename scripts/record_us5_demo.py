"""Record a 60-second offline terminal demo as an asciinema v2 cast."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> None:
    target = Path("docs/demos/us5.cast")
    started = time.monotonic()
    with target.open("w") as recording:
        recording.write(
            json.dumps(
                {
                    "version": 2,
                    "width": 110,
                    "height": 30,
                    "title": "FinTrace US5: offline eval gate and token budget demonstration",
                    "env": {"TERM": "xterm-256color"},
                }
            )
            + "\n"
        )

        def emit(text: str) -> None:
            recording.write(
                json.dumps([round(time.monotonic() - started, 3), "o", text.replace("\n", "\r\n")])
                + "\n"
            )
            recording.flush()

        emit(
            "FinTrace US5 — 60-second offline terminal demo\n"
            "Real local test execution; no live Vertex AI or Cloud Trace export.\n\n"
        )
        commands = [
            [sys.executable, "-m", "pytest", "-q", "tests/test_us5_observability.py"],
            [sys.executable, "-m", "google.adk.cli", "eval", "--help"],
        ]
        for command in commands:
            emit("$ " + " ".join(["python", *command[1:]]) + "\n")
            result = subprocess.run(  # noqa: S603 - fixed local commands
                command,
                text=True,
                capture_output=True,
                check=False,  # noqa: S603
                env={**os.environ, "PYTHONWARNINGS": "ignore"},
            )
            emit(result.stdout + result.stderr + f"Exit status: {result.returncode}\n\n")
        emit(
            "Gate: make eval checks every ADK result and rejects missing/failed results.\n"
            "CI: federated GCP credentials required; Docker build depends on eval-gate.\n"
            "Budget: reserves UTF-8 input bytes + max output before each model call.\n"
            "Telemetry: CLOUD_TRACE_ENABLED=true exports ADK spans with content disabled.\n"
            "See README for credential setup, limitations, and live Cloud Trace verification.\n"
        )
        time.sleep(max(0, 60 - (time.monotonic() - started)))
        emit("\n60-second offline demo complete.\n")


if __name__ == "__main__":
    main()
