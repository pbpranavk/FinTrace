"""GitHub half of setup_us5_ci_auth.sh; requires only Python's standard library."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ".github/workflows/ci.yml"
CHECK_NAME = "Golden ADK eval gate"
RULESET_NAME = "FinTrace golden eval gate"
EVAL_BUNDLE = (
    WORKFLOW,
    "earnings_research_agent/evals/golden_set.evalset.json",
    "earnings_research_agent/evals/smoke.evalset.json",
    "earnings_research_agent/evals/test_config.json",
    "earnings_research_agent/evals/runtime_status.py",
)


def command(*args: str, payload: Any = None) -> str:
    executable = shutil.which("gh")
    if executable is None:
        raise RuntimeError("GitHub CLI is required. Run the shell setup script.")
    result = subprocess.run(  # noqa: S603 - CLI arguments, never shell input
        [executable, *args],
        input=json.dumps(payload) if payload is not None else None,
        text=True,
        stdout=subprocess.PIPE,
        timeout=120,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"GitHub CLI failed: gh {' '.join(args)}")
    return result.stdout


def api(endpoint: str, *, method: str = "GET", payload: Any = None) -> Any:
    args = ["api", endpoint, "--method", method]
    if payload is not None:
        args.extend(["--input", "-"])
    output = command(*args, payload=payload)
    return json.loads(output) if output.strip() else None


def content(repo: str, path: str) -> tuple[dict[str, Any], bytes]:
    entry = api(f"repos/{repo}/contents/{path}?ref=main")
    return entry, base64.b64decode(entry["content"])


def preflight(repo: str) -> None:
    info = command("repo", "view", repo, "--json", "viewerPermission,defaultBranchRef")
    info = json.loads(info)
    if info["viewerPermission"] != "ADMIN":
        raise RuntimeError("GitHub repository ADMIN access is required to enforce the eval gate.")
    if info["defaultBranchRef"]["name"] != "main":
        raise RuntimeError("This repository's CI expects main as the default branch.")
    # Check the rules API before making cloud changes. Plan restrictions fail here.
    api(f"repos/{repo}/rulesets?includes_parents=false&per_page=100")
    api(f"repos/{repo}/actions/permissions")
    for path in (
        "scripts/eval_gate.py",
        "earnings_research_agent/observability.py",
        "earnings_research_agent/agent.py",
        "earnings_research_agent/config.py",
        "pyproject.toml",
        "Makefile",
    ):
        _, remote = content(repo, path)
        if remote != (ROOT / path).read_bytes():
            raise RuntimeError(f"Commit and push {path} to main before setup; remote code differs.")
    content(repo, WORKFLOW)
    print("GitHub admin access and committed eval code verified.", flush=True)


def publish_workflow(repo: str) -> str:
    """Publish only the eval bundle as one commit; reject concurrent branch updates."""
    base = api(f"repos/{repo}/commits/main")
    base_tree = base["commit"]["tree"]["sha"]
    remote = api(f"repos/{repo}/git/trees/{base_tree}?recursive=1")
    if remote.get("truncated"):
        raise RuntimeError("Repository tree listing was truncated; cannot verify eval files.")
    entries = {entry["path"]: entry for entry in remote["tree"]}
    changes = []
    for path in EVAL_BUNDLE:
        data = (ROOT / path).read_bytes()
        # Git blob identity, not a security digest.
        blob_sha = hashlib.sha1(  # noqa: S324 - Git object format
            b"blob " + str(len(data)).encode() + b"\0" + data,
            usedforsecurity=False,
        ).hexdigest()
        if entries.get(path, {}).get("sha") == blob_sha:
            continue
        blob = api(
            f"repos/{repo}/git/blobs",
            method="POST",
            payload={
                "content": base64.b64encode(data).decode(),
                "encoding": "base64",
            },
        )
        changes.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    if not changes:
        return str(base["sha"])
    print(
        "Publishing the eval bundle in one commit: "
        + ", ".join(change["path"] for change in changes),
        flush=True,
    )
    tree = api(
        f"repos/{repo}/git/trees",
        method="POST",
        payload={
            "base_tree": base_tree,
            "tree": changes,
        },
    )
    commit = api(
        f"repos/{repo}/git/commits",
        method="POST",
        payload={
            "message": "ci: validate runtime facts and enable verified eval setup",
            "tree": tree["sha"],
            "parents": [base["sha"]],
        },
    )
    api(
        f"repos/{repo}/git/refs/heads/main",
        method="PATCH",
        payload={
            "sha": commit["sha"],
            "force": False,
        },
    )
    return str(commit["sha"])


def run_evals(repo: str, sha: str) -> tuple[str, int]:
    title = f"FinTrace eval setup {uuid.uuid4().hex}"
    # A previously disabled workflow must also be re-enabled for dispatch.
    api(f"repos/{repo}/actions/workflows/ci.yml/enable", method="PUT")
    api(
        f"repos/{repo}/actions/workflows/ci.yml/dispatches",
        method="POST",
        payload={
            "ref": "main",
            "inputs": {"setup_id": title},
        },
    )
    deadline = time.monotonic() + 1200
    run = None
    while time.monotonic() < deadline:
        if run is None:
            runs = api(
                f"repos/{repo}/actions/workflows/ci.yml/runs"
                "?event=workflow_dispatch&branch=main&per_page=100"
            )["workflow_runs"]
            run = next((r for r in runs if r["display_title"] == title), None)
            if run is None:
                time.sleep(10)
                continue
            if run["head_sha"] != sha:
                raise RuntimeError("main changed during setup. Rerun to verify its latest commit.")
            print(f"Waiting for evals: {run['html_url']}", flush=True)
        run = api(f"repos/{repo}/actions/runs/{run['id']}")
        if run["status"] == "completed":
            break
        time.sleep(15)
    else:
        raise RuntimeError("Timed out waiting for GitHub evals; inspect Actions and rerun setup.")

    jobs = api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
    gate = next((job for job in jobs if job["name"] == CHECK_NAME), None)
    if run["conclusion"] != "success" or gate is None or gate["conclusion"] != "success":
        print(
            command("run", "view", str(run["id"]), "--repo", repo, "--log-failed"), file=sys.stderr
        )
        raise RuntimeError(
            f"Live evals did not pass. Inspect {run['html_url']}; setup is incomplete."
        )
    # Bind the required check to its actual GitHub App, rather than any status writer.
    check = api(gate["check_run_url"])
    if api(f"repos/{repo}/commits/main")["sha"] != sha:
        raise RuntimeError("main changed while evals ran. Rerun to verify its latest commit.")
    return run["html_url"], check["app"]["id"]


def ruleset_payload(app_id: int) -> dict[str, Any]:
    return {
        "name": RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
        "rules": [
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": True,
                    "do_not_enforce_on_create": False,
                    "required_status_checks": [{"context": CHECK_NAME, "integration_id": app_id}],
                },
            }
        ],
    }


def protect_branch(repo: str, app_id: int) -> None:
    rulesets = api(f"repos/{repo}/rulesets?includes_parents=false&per_page=100")
    matches = [r for r in rulesets if r["name"] == RULESET_NAME]
    if len(matches) > 1:
        raise RuntimeError("Duplicate FinTrace rulesets found; review them before continuing.")
    endpoint = f"repos/{repo}/rulesets"
    method = "POST"
    if matches:
        endpoint += f"/{matches[0]['id']}"
        method = "PUT"
        existing = api(endpoint)
        if any(rule["type"] != "required_status_checks" for rule in existing["rules"]):
            raise RuntimeError("FinTrace ruleset has additional rules; refusing to overwrite them.")
        checks = [
            check
            for rule in existing["rules"]
            for check in rule.get("parameters", {}).get("required_status_checks", [])
        ]
        if any(check["context"] != CHECK_NAME for check in checks):
            raise RuntimeError("FinTrace ruleset has additional checks; refusing to remove them.")
    saved = api(endpoint, method=method, payload=ruleset_payload(app_id))
    actual = api(f"repos/{repo}/rulesets/{saved['id']}")
    desired = ruleset_payload(app_id)
    if any(actual.get(key) != desired[key] for key in desired):
        raise RuntimeError("GitHub did not retain the expected required eval ruleset.")


def finish(repo: str) -> None:
    permissions = api(f"repos/{repo}/actions/permissions")
    if not permissions["enabled"]:
        api(
            f"repos/{repo}/actions/permissions",
            method="PUT",
            payload={
                "enabled": True,
                "allowed_actions": permissions["allowed_actions"],
            },
        )
    variables = {
        "GCP_PROJECT_ID": os.environ["PROJECT_ID"],
        "GCP_WORKLOAD_IDENTITY_PROVIDER": os.environ["PROVIDER_NAME"],
        "GCP_EVAL_SERVICE_ACCOUNT": os.environ["SA_EMAIL"],
        "GCP_EVAL_LOCATION": os.environ.get("EVAL_VERTEX_LOCATION", "global"),
        "EVAL_ADK_MODEL": os.environ.get("EVAL_ADK_MODEL", "gemini-3.5-flash"),
    }
    for name, value in variables.items():
        command("variable", "set", name, "--repo", repo, "--body", value)
    # Read back values instead of treating a successful write as verification.
    for name, expected in variables.items():
        if api(f"repos/{repo}/actions/variables/{name}")["value"] != expected:
            raise RuntimeError(f"GitHub variable verification failed: {name}")
    sha = publish_workflow(repo)
    url, app_id = run_evals(repo, sha)
    protect_branch(repo, app_id)
    print(
        f"\nEval setup complete. Live GitHub evals passed: {url}\n"
        "GCP federation and GitHub variables configured; main requires the eval check.\n"
        "Runtime service deployment is separate from eval setup.\n"
        "If the script published a workflow commit, run git pull --ff-only "
        "when your tree is clean.",
        flush=True,
    )


if __name__ == "__main__":
    try:
        repo = os.environ["GITHUB_REPOSITORY"]
        if sys.argv[1:] == ["preflight"]:
            preflight(repo)
        elif sys.argv[1:] == ["finish"]:
            finish(repo)
        else:
            raise RuntimeError("Run ./scripts/setup_us5_ci_auth.sh instead.")
    except (RuntimeError, KeyError, subprocess.TimeoutExpired) as error:
        print(f"Eval setup incomplete: {error}", file=sys.stderr)
        sys.exit(1)
