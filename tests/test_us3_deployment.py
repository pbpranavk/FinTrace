"""Exercise deployment without cloud mutations and service authentication without credentials."""

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from earnings_research_agent.tools.pipeline_tools import _call_tool_api

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("build_fails", [False, True])
@pytest.mark.parametrize("deploy_ui", [False, True])
@pytest.mark.parametrize("public", [False, True])
def test_deploy_script_with_fake_gcloud(tmp_path, build_fails, deploy_ui, public):
    fake = tmp_path / "gcloud"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "with open(os.environ['COMMAND_LOG'], 'a') as f:\n"
        "    f.write(json.dumps(args) + '\\n')\n"
        "if args[:3] == ['run', 'services', 'describe']:\n"
        "    print('https://tool-api.example.run.app')\n"
        "if args[:2] == ['builds', 'submit']:\n"
        "    source = Path(args[2])\n"
        "    assert (source / 'Dockerfile').exists()\n"
        "    assert (source / 'earnings_research_agent/sub_agents/workflow.py').exists()\n"
        "    assert not list(source.rglob('.env*'))\n"
        "    assert not (source / '.git').exists()\n"
        "    assert not (source / 'env.json').exists()\n"
        "    if os.environ.get('DEPLOY_UI') == 'true':\n"
        "        assert (source / 'frontend/package-lock.json').exists()\n"
        "        assert (source / 'frontend/src/App.tsx').exists()\n"
        "        assert not (source / 'frontend/node_modules').exists()\n"
        "    if os.environ.get('FAIL_BUILD') == '1': sys.exit(1)\n"
        "if args[:2] == ['run', 'deploy']:\n"
        "    path = next(a.split('=', 1)[1] for a in args if a.startswith('--env-vars-file='))\n"
        "    env = json.loads(Path(path).read_text())\n"
        "    assert env['TOOL_API_AUTH_MODE'] == 'google'\n"
        "    assert env['GOOGLE_GENAI_USE_VERTEXAI'] == 'TRUE'\n"
        "    assert env['GOOGLE_CLOUD_LOCATION'] == 'global'\n"
        "    assert env['ADK_MODEL'] == 'gemini-3.5-flash'\n"
        "    assert 'GOOGLE_APPLICATION_CREDENTIALS' not in env\n"
    )
    fake.chmod(0o755)
    command_log = tmp_path / "commands.jsonl"
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "TMPDIR"}}
    env.update(
        PATH=f"{tmp_path}:{env['PATH']}",
        GOOGLE_CLOUD_PROJECT="test-project",
        ENV_FILE=str(tmp_path / "absent.env"),
        COMMAND_LOG=str(command_log),
        FAIL_BUILD="1" if build_fails else "0",
        DEPLOY_UI="true" if deploy_ui else "false",
        ALLOW_PUBLIC_AGENT="true" if public else "false",
    )
    result = subprocess.run(  # noqa: S603
        ["/bin/bash", str(ROOT / "scripts/deploy_us3_cloud_run.sh")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    calls = [json.loads(line) for line in command_log.read_text().splitlines()]
    deployments = [c for c in calls if c[:2] == ["run", "deploy"]]
    if build_fails:
        assert result.returncode != 0
        assert not deployments
    else:
        assert result.returncode == 0, result.stderr
        assert len(deployments) == 1
        assert (
            "--allow-unauthenticated" if deploy_ui and public else "--no-allow-unauthenticated"
        ) in deployments[0]
        assert ("--command=uvicorn" if deploy_ui else "--command=adk") in deployments[0]
        assert (
            "--service-account=fintrace-agent@test-project.iam.gserviceaccount.com"
            in deployments[0]
        )


def test_google_identity_token_attached(monkeypatch):
    monkeypatch.setenv("TOOL_API_BASE_URL", "https://tool-api.example.run.app")
    monkeypatch.setenv("TOOL_API_AUTH_MODE", "google")
    monkeypatch.delenv("TOOL_API_AUDIENCE", raising=False)
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'{"facts": []}'
    with (
        patch("google.oauth2.id_token.fetch_id_token", return_value="test-token") as token,
        patch("urllib.request.urlopen", return_value=response) as urlopen,
    ):
        assert _call_tool_api("/v1/financials") == {"facts": []}
    assert token.call_args.args[1] == "https://tool-api.example.run.app"
    assert urlopen.call_args.args[0].get_header("Authorization") == "Bearer test-token"


def test_identity_failure_does_not_send_request_or_expose_token(monkeypatch):
    monkeypatch.setenv("TOOL_API_BASE_URL", "https://tool-api.example.run.app")
    monkeypatch.setenv("TOOL_API_AUTH_MODE", "google")
    with (
        patch("google.oauth2.id_token.fetch_id_token", side_effect=RuntimeError("secret-token")),
        patch("urllib.request.urlopen") as urlopen,
    ):
        result = _call_tool_api("/v1/financials")
    assert "error" in result
    assert "secret-token" not in str(result)
    urlopen.assert_not_called()


def test_proxy_browser_origin_allowed_and_untrusted_origin_denied(tmp_path):
    from click.testing import CliRunner
    from fastapi.testclient import TestClient
    from google.adk.cli.cli_tools_click import main

    allowed = ["http://localhost:8080"]
    # Exercise the same CLI arguments shipped in the deployment script.
    script = (ROOT / "scripts/deploy_us3_cloud_run.sh").read_text()
    import re

    args = re.search(r"--args='\^\|\^([^']+)'", script).group(1).split("|")
    args[-1] = str(tmp_path)
    with (
        patch("uvicorn.Server.run"),
        patch("uvicorn.Config", wraps=__import__("uvicorn").Config) as config,
    ):
        result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    app = config.call_args.args[0]
    # The proxy forwards the Cloud Run host while the browser sends its localhost origin.
    with TestClient(app, base_url="https://agent.example.run.app") as client:
        for origin in allowed:
            response = client.get("/list-apps", headers={"Origin": origin})
            assert response.status_code == 200
        response = client.get("/list-apps", headers={"Origin": "https://untrusted.example"})
        assert response.status_code == 403
