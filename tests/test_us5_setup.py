"""Verify setup orchestration without credentials, cloud mutations, or GitHub writes."""

import json
from types import SimpleNamespace

import pytest
from scripts import setup_us5_evals as setup


def test_preflight_rejects_missing_admin_before_any_writes(monkeypatch):
    monkeypatch.setattr(
        setup,
        "command",
        lambda *a, **k: json.dumps(
            {
                "viewerPermission": "WRITE",
                "defaultBranchRef": {"name": "main"},
            }
        ),
    )
    monkeypatch.setattr(setup, "api", lambda *a, **k: pytest.fail("No API writes permitted"))
    with pytest.raises(RuntimeError, match="ADMIN"):
        setup.preflight("owner/repo")


def test_publish_bundle_is_atomic_and_rejects_force_push(monkeypatch):
    writes = []

    def fake_api(endpoint, **kwargs):
        if kwargs:
            writes.append((endpoint, kwargs))
            return {"sha": "new-object"}
        if endpoint.endswith("/commits/main"):
            return {"sha": "old-commit", "commit": {"tree": {"sha": "base-tree"}}}
        return {"tree": []}

    monkeypatch.setattr(setup, "api", fake_api)
    assert setup.publish_workflow("owner/repo") == "new-object"
    tree_write = next(request for endpoint, request in writes if endpoint.endswith("/git/trees"))
    assert tree_write["payload"]["base_tree"] == "base-tree"
    assert {entry["path"] for entry in tree_write["payload"]["tree"]} == set(setup.EVAL_BUNDLE)
    assert writes[-1][0].endswith("/git/refs/heads/main")
    assert writes[-1][1]["payload"] == {"sha": "new-object", "force": False}
    commit = next(request for endpoint, request in writes if endpoint.endswith("/git/commits"))
    assert commit["payload"]["parents"] == ["old-commit"]


@pytest.mark.parametrize(
    "conclusion,gate_present",
    [
        ("success", True),
        ("failure", True),
        ("success", False),
        ("skipped", True),
    ],
)
def test_dispatch_requires_exact_successful_eval_job(monkeypatch, conclusion, gate_present):
    monkeypatch.setattr(setup.uuid, "uuid4", lambda: SimpleNamespace(hex="unique"))
    monkeypatch.setattr(setup, "command", lambda *a, **k: "failure log")
    run = {
        "id": 1,
        "display_title": "FinTrace eval setup unique",
        "head_sha": "abc",
        "status": "completed",
        "conclusion": "success",
        "html_url": "https://example/run/1",
    }

    def fake_api(endpoint, **kwargs):
        if endpoint.endswith("/dispatches"):
            assert kwargs["payload"]["inputs"]["setup_id"] == run["display_title"]
            return None
        if "/workflows/ci.yml/runs?" in endpoint:
            return {"workflow_runs": [run]}
        if "/jobs?" in endpoint:
            return {
                "jobs": [
                    {
                        "name": setup.CHECK_NAME,
                        "conclusion": conclusion,
                        "check_run_url": "https://example/check/1",
                    }
                ]
                if gate_present
                else []
            }
        if endpoint == "https://example/check/1":
            return {"app": {"id": 123}}
        if endpoint.endswith("/commits/main"):
            return {"sha": "abc"}
        return run

    monkeypatch.setattr(setup, "api", fake_api)
    if conclusion == "success" and gate_present:
        assert setup.run_evals("owner/repo", "abc") == (run["html_url"], 123)
    else:
        with pytest.raises(RuntimeError, match="did not pass"):
            setup.run_evals("owner/repo", "abc")


def test_ruleset_preserves_other_rulesets_and_binds_check_to_app(monkeypatch):
    writes = []
    expected = setup.ruleset_payload(123)

    def fake_api(endpoint, **kwargs):
        if "includes_parents" in endpoint:
            return [{"id": 8, "name": "Existing unrelated protections"}]
        if kwargs:
            writes.append((endpoint, kwargs))
            return {"id": 9}
        return expected

    monkeypatch.setattr(setup, "api", fake_api)
    setup.protect_branch("owner/repo", 123)
    assert len(writes) == 1
    assert writes[0][1] == {"method": "POST", "payload": expected}
    assert expected["conditions"]["ref_name"]["include"] == ["refs/heads/main"]
    assert expected["bypass_actors"] == []
    check = expected["rules"][0]["parameters"]["required_status_checks"][0]
    assert check == {"context": setup.CHECK_NAME, "integration_id": 123}


def test_setup_failure_never_prints_complete_or_applies_protection(monkeypatch, capsys):
    for key in ("PROJECT_ID", "PROVIDER_NAME", "SA_EMAIL"):
        monkeypatch.setenv(key, key)
    variables = {}

    def fake_command(*args):
        variables[args[2]] = args[-1]

    monkeypatch.setattr(setup, "command", fake_command)
    monkeypatch.setattr(
        setup,
        "api",
        lambda endpoint: (
            {"enabled": True}
            if endpoint.endswith("/permissions")
            else {"value": variables[endpoint.rsplit("/", 1)[-1]]}
        ),
    )
    monkeypatch.setattr(setup, "publish_workflow", lambda repo: "abc")

    def fail_evals(*args):
        raise RuntimeError("eval failed")

    monkeypatch.setattr(setup, "run_evals", fail_evals)
    monkeypatch.setattr(setup, "protect_branch", lambda *a: pytest.fail("No false enforcement"))
    with pytest.raises(RuntimeError, match="eval failed"):
        setup.finish("owner/repo")
    assert "Eval setup complete" not in capsys.readouterr().out


@pytest.mark.parametrize("existing,eval_fails", [(False, False), (True, False), (True, True)])
def test_complete_shell_setup_with_fake_clis(tmp_path, existing, eval_fails):
    import os
    import subprocess

    fake = tmp_path / "gcloud"
    fake.write_text("""#!/usr/bin/env python3
import base64, hashlib, json, os, sys
from pathlib import Path
args = sys.argv[1:]
statefile = Path(os.environ['FAKE_STATE'])
state = json.loads(statefile.read_text()) if statefile.exists() else {'variables': {}}
with open(os.environ['COMMAND_LOG'], 'a') as log:
    log.write(json.dumps([Path(sys.argv[0]).name, *args]) + '\\n')
if Path(sys.argv[0]).name == 'gcloud':
    if args[:2] == ['auth', 'list']: print('user@example.com')
    elif args[:2] == ['projects', 'describe']: print('123456')
    elif 'list' in args and os.environ['EXISTING'] == '1': print('existing-resource')
    elif args[:4] == ['iam', 'workload-identity-pools', 'providers', 'describe']:
        print(json.dumps({'state': 'ACTIVE', 'oidc': {
            'issuerUri': 'https://token.actions.githubusercontent.com'},
            'attributeMapping': {'google.subject': 'assertion.sub',
                                 'attribute.repository': 'assertion.repository'},
            'attributeCondition': "assertion.repository == 'owner/repo'"}))
    sys.exit(0)
if args[:2] == ['auth', 'status']: sys.exit(0)
if args[:2] == ['repo', 'view']:
    print(json.dumps({'viewerPermission': 'ADMIN', 'defaultBranchRef': {'name': 'main'}}))
elif args[:2] == ['variable', 'set']:
    state['variables'][args[2]] = args[-1]
elif args[:2] == ['run', 'view']: print('live eval failure log')
elif args[0] == 'api':
    endpoint = args[1]
    method = args[args.index('--method') + 1]
    payload = json.load(sys.stdin) if '--input' in args else None
    result = None
    if '/contents/' in endpoint:
        path = endpoint.split('/contents/', 1)[1].split('?', 1)[0]
        if method == 'PUT': result = {'commit': {'sha': 'abc'}}
        else:
            data = (Path(os.environ['SOURCE_ROOT']) / path).read_bytes()
            result = {'sha': 'file-sha', 'content': base64.b64encode(data).decode()}
    elif endpoint.endswith('/actions/permissions'): result = {'enabled': True}
    elif '/actions/variables/' in endpoint:
        result = {'value': state['variables'][endpoint.rsplit('/', 1)[-1]]}
    elif endpoint.endswith('/dispatches'):
        state['title'] = payload['inputs']['setup_id']
    elif '/actions/workflows/ci.yml/runs?' in endpoint:
        result = {'workflow_runs': [{'id': 1, 'head_sha': 'abc',
            'display_title': state['title'], 'html_url': 'https://example/run/1'}]}
    elif endpoint.endswith('/actions/runs/1'):
        result = {'id': 1, 'status': 'completed', 'conclusion': 'success',
                  'html_url': 'https://example/run/1'}
    elif '/jobs?' in endpoint:
        result = {'jobs': [{'name': 'Golden ADK eval gate',
            'conclusion': 'failure' if os.environ['EVAL_FAILS'] == '1' else 'success',
            'check_run_url': 'https://example/check/1'}]}
    elif endpoint == 'https://example/check/1': result = {'app': {'id': 123}}
    elif endpoint.endswith('/commits/main'):
        result = {'sha': 'abc', 'commit': {'tree': {'sha': 'base-tree'}}}
    elif '/git/trees/base-tree?' in endpoint:
        paths = ['.github/workflows/ci.yml',
                 'earnings_research_agent/evals/golden_set.evalset.json',
                 'earnings_research_agent/evals/smoke.evalset.json',
                 'earnings_research_agent/evals/test_config.json',
                 'earnings_research_agent/evals/runtime_status.py']
        entries = []
        for path in paths:
            data = (Path(os.environ['SOURCE_ROOT']) / path).read_bytes()
            raw = b'blob ' + str(len(data)).encode() + bytes([0]) + data
            digest = hashlib.sha1(raw).hexdigest()
            entries.append({'path': path, 'sha': digest})
        result = {'tree': entries}
    elif '/rulesets?' in endpoint: result = []
    elif endpoint.endswith('/rulesets') and method == 'POST':
        state['ruleset'] = payload
        result = {'id': 9}
    elif endpoint.endswith('/rulesets/9'): result = state['ruleset']
    if result is not None: print(json.dumps(result))
statefile.write_text(json.dumps(state))
""")
    fake.chmod(0o755)
    (tmp_path / "gh").symlink_to(fake)
    log = tmp_path / "commands.jsonl"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "PROJECT_ID": "test-project",
        "GITHUB_REPOSITORY": "owner/repo",
        "SOURCE_ROOT": str(setup.ROOT),
        "FAKE_STATE": str(tmp_path / "state.json"),
        "COMMAND_LOG": str(log),
        "EXISTING": str(int(existing)),
        "EVAL_FAILS": str(int(eval_fails)),
    }
    result = subprocess.run(  # noqa: S603 - fake local CLI tools
        ["/bin/bash", str(setup.ROOT / "scripts/setup_us5_ci_auth.sh")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    protection_writes = [
        c for c in calls if c[0] == "gh" and "/rulesets" in " ".join(c) and "POST" in c
    ]
    assert not any(c[1:3] == ["run", "deploy"] for c in calls)
    assert not any("keys" in c for c in calls)
    if eval_fails:
        assert result.returncode != 0
        assert "Eval setup complete" not in result.stdout
        assert not protection_writes
        assert "live eval failure log" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert "Eval setup complete" in result.stdout
        assert len(protection_writes) == 1
        if existing:
            assert not any("create-oidc" in c for c in calls)
        else:
            assert any("create-oidc" in c for c in calls)
