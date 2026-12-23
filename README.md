# FinTrace — Earnings Research Agent

Google ADK repository scaffold for the **FinTrace Earnings Research Agent**, pre-wired for Vertex AI authentication, Google Cloud Secret Manager, Google Cloud Model Armor, Docker/Compose local development, and CI lint/test checks.

## Repository Structure

```text
.
├── earnings_research_agent/
│   ├── __init__.py          # Exports app & root_agent for ADK discovery
│   ├── agent.py             # Root LlmAgent & ADK App wiring
│   ├── config.py            # Environment & Vertex AI settings
│   ├── secrets.py           # Secret Manager wrapper with local env fallback
│   ├── model_armor.py       # Model Armor screening service & ADK callbacks/plugin
│   ├── sub_agents/          # Registry for specialized domain sub-agents
│   ├── tools/               # Tool registry & get_runtime_status smoke tool
│   └── evals/               # ADK evaluation config and smoke evalset
├── tests/                   # Offline unit & schema tests
├── .github/workflows/ci.yml # Ruff, mypy, pytest, and Docker build checks
├── Dockerfile
├── compose.yaml
├── Makefile
├── pyproject.toml
└── .env.example
```

## Local Setup

1. **Create a virtual environment and install dependencies** (Python 3.11+):
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   make install
   ```

2. **Configure environment variables**:
   ```bash
   cp .env.example .env
   ```
   Set `GOOGLE_CLOUD_PROJECT` and `GOOGLE_CLOUD_LOCATION` in `.env`.

3. **Authenticate with Google Cloud (Vertex AI ADC)**:
   ```bash
   gcloud auth application-default login
   gcloud config set project <your-gcp-project-id>
   ```
   For non-interactive environments, you can alternatively set `GOOGLE_APPLICATION_CREDENTIALS` to a service account key path (never commit key files).

## Secret Manager & Model Armor

- **Secret Manager (`earnings_research_agent/secrets.py`)**
  - Set `USE_SECRET_MANAGER=true` to fetch secrets via `projects/<project>/secrets/<id>/versions/latest` using ADC.
  - Optional: set `SECRET_MANAGER_PRELOAD_IDS=secret-a,secret-b` to preload secrets at startup.
  - When `USE_SECRET_MANAGER=false`, lookups fall back to local environment variables (uppercased with hyphens replaced by underscores).

- **Model Armor (`earnings_research_agent/model_armor.py`)**
  - Enable the Model Armor API in your GCP project and create regional prompt/response templates.
  - Set `MODEL_ARMOR_ENABLED=true`, `MODEL_ARMOR_LOCATION`, `MODEL_ARMOR_PROMPT_TEMPLATE`, and/or `MODEL_ARMOR_RESPONSE_TEMPLATE`.
  - Screening attaches to `root_agent` via `before_model_callback` and `after_model_callback` (fail-closed by default via `MODEL_ARMOR_FAIL_CLOSED=true`).
  - `build_model_armor_plugin(settings)` is also available for ADK's native `ModelArmorPlugin`.

## Running Locally

```bash
make web    # Launch ADK Dev UI on http://localhost:8000
make run    # Run interactive CLI session
make eval   # Run ADK smoke evaluation set
```

## Docker & Compose

```bash
make docker-up    # Build and run with ~/.config/gcloud mounted read-only
make docker-down
```

Override `GCLOUD_CONFIG_DIR` if your ADC credentials live outside `~/.config/gcloud`.

## Quality Checks

```bash
make lint       # ruff check + ruff format --check
make typecheck  # mypy earnings_research_agent
make test       # pytest
```

## US3 Agentic Engine

Financial requests transfer to `research_workflow`: an ADK structured-output `planner`
produces a validated `ResearchPlan`, then the evidence workflow runs `filing_retriever`
and `quant_analyst` concurrently. Fact requests also run concurrently (at most 12).
The deterministic `critic` normalizes curated metric aliases and requires exact ticker,
metric, date range and unit matches. It checks annual/quarterly duration, preserves the
source filing year separately (SEC `fy`/`fp` describe the reporting filing, including
comparative facts), rejects conflicting/nonfinite values and missing citations, and
recomputes differences, ratios and growth percentages using Python Decimal arithmetic.
No generated code is executed.

Evidence retrieval and verification have two attempts by default (hard cap: three).
The `synthesizer` returns JSON validated as `ResearchMemo`, also stored in ADK state
under `research_memo`. Incomplete or ambiguous evidence produces `status: refused`
with explicit `missing_facts` and no published numbers. Each invocation replans the
current request; the planner uses the same Model Armor callbacks as the coordinator.
Supported output is a structured factual memo, not free-form investment advice.

The backend must have the requested filings and XBRL facts indexed and
`TOOL_API_BASE_URL` configured. Run `pytest tests/test_us3_engine.py` for offline
coverage of concurrency, arithmetic, ambiguity and retry exhaustion.

## Deploy the US3 agent to Cloud Run

First deploy the US2 backend using `scripts/deploy_us2_cloud_run.sh`. Then authenticate
with `gcloud auth login`, set `GOOGLE_CLOUD_PROJECT` in `.env`, and run:

```bash
./scripts/deploy_us3_cloud_run.sh
```

This builds the current local agent source, creates the `fintrace-agent` runtime
service account, grants Vertex AI access and permission to invoke the existing
`fintrace-tool-api`, and deploys a private `fintrace-agent` service. It scales to
zero, with one instance and one concurrent request. The script uploads only approved
build files and agent source; local `.env` and credential files are excluded.
Cloud Build and Cloud Run usage can incur charges.

The deploying account needs permission to enable APIs, build/push images, create and
act as the runtime service account, update project/service IAM, and deploy Cloud Run.
The project's Cloud Build identity also needs permission to push to Artifact Registry.
The script stops on errors; infrastructure/IAM changes before a failure remain in place.

It reads `.env` as data, with exported variables taking precedence. Optional settings:

| Variable | Default / purpose |
|---|---|
| `GOOGLE_CLOUD_LOCATION` | `us-central1` |
| `AGENT_SERVICE` | `fintrace-agent` |
| `TOOL_API_SERVICE` | `fintrace-tool-api`, in the same project |
| `TOOL_API_REGION` | Agent region |
| `AR_REPO` | `fintrace-demo` |
| `ADK_MODEL` | `gemini-3.5-flash` |
| `VERTEX_AI_LOCATION` | `global`; separate from the Cloud Run region |
| `TOOL_API_KEY_SECRET` | Existing same-project Secret Manager secret ID if the API also requires an API key |
| `MODEL_ARMOR_*` | Forwarded from `.env`; configured templates must already exist |
| `SECRET_MANAGER_PRELOAD_IDS` | Comma-separated existing same-project secret IDs; access granted individually |

Local credential paths and plaintext API keys are never deployed. On Cloud Run the
agent uses its attached service account to obtain Google identity tokens for the
private API. For a local public backend, `TOOL_API_AUTH_MODE` defaults to `none`.

After deployment, open the private ADK UI through the command printed by the script:

```bash
gcloud run services proxy fintrace-agent \
  --project=YOUR_PROJECT_ID --region=us-central1 --port=8080
```

Visit `http://localhost:8080`. Your account needs Cloud Run Invoker permission.
Confirm a research request returns a validated memo, and a request for unavailable
facts returns a refusal. Deployment readiness alone does not verify data or model access.
This demo uses ephemeral ADK sessions; durable multi-instance session storage is not configured.

If the proxy loads a blank UI and browser requests return
`403 Forbidden: origin not allowed`, update the deployed startup arguments:

```bash
gcloud run services update fintrace-agent \
  --project=YOUR_PROJECT_ID --region=us-central1 \
  --command=adk \
  --args='^|^web|--host|0.0.0.0|--port|8080|--allow_origins|http://localhost:8080|.'
```

This uses the existing image and explicitly permits the local proxy's browser origin.
The Dockerfile and US3 deployment script include this origin for future deployments.

Financial fact queries deliberately omit the SEC reporting-year filter and fetch up to
500 rows per metric, then match exact dates locally. A full 500-row response is refused
as potentially truncated. Missing historical periods still require ingestion; fixing
metric aliases and reporting-year semantics does not create unavailable facts.

## US4 React Research Desk

The React UI displays validated research memos beside live ADK workflow activity.
It includes AAPL/MSFT/NVDA sample prompts, exact-period financial facts, source
accession/fact IDs, expandable filing excerpts with HTTPS SEC links, Python math
results, refusal reasons, request parameters, retries, and JSON memo export.
Sample prompts do not imply that historical data for each company is indexed.

The FastAPI endpoint `POST /api/research` accepts `{"question": "..."}` and streams
SSE events: `trace`, `plan`, `memo`, `error`, then `done`. Traces describe operational
steps and evidence checks, not model thought text. Each request gets an isolated,
server-generated ADK session which is deleted after completion or cancellation.
The stream emits heartbeats and has a 240-second bound; tool queries and planner
retries retain the US3 limits. Cancel a run using **Stop research**.

Deploy to the same private `fintrace-agent` Cloud Run service:

```bash
./scripts/deploy_us4_cloud_run.sh
gcloud run services proxy fintrace-agent \
  --project=YOUR_PROJECT_ID --region=us-central1 --port=8080
```

Open **http://localhost:8080/** for the React workspace. The prior `/dev-ui/` route
belongs to `adk web`; the React deployment serves the UI at `/`. Set `AGENT_SERVICE`
to another service name to keep the ADK UI deployment separately. The US4 script
reuses US3 IAM, private API authentication, Secret Manager bindings, and model
settings. It builds the frontend with Node 22 in `Dockerfile.ui` and serves its
static assets and SSE API from the same origin. No credentials enter the frontend
bundle. Source uploads exclude `.env`, credentials, `node_modules`, and local builds.

For local development (Node 22.12+ and Python 3.11+):

```bash
# Install Python dependencies in your virtual environment first.
pip install -e '.[dev]'
gcloud auth application-default login

# Terminal 1: private tool API proxy (if using the deployed US2 backend).
gcloud run services proxy fintrace-tool-api \
  --project=YOUR_PROJECT_ID --region=us-central1 --port=8081

# Terminal 2: backend, using the authenticated proxy for tool calls.
TOOL_API_BASE_URL=http://127.0.0.1:8081 TOOL_API_AUTH_MODE=none make ui

# Terminal 3: React development server with /api proxied to :8000.
npm --prefix frontend ci
make ui-dev
```

Open `http://localhost:5173`. For the production-style local view, run
`make ui-build`, then open `http://localhost:8000` while `make ui` is running.
For browser tests, run `cd frontend && npx playwright install chromium`, then
`npm run build && npm test && npm run test:e2e`. Backend SSE, privacy and
cancellation checks run with `pytest tests/test_us4_ui.py`.

The service defaults to Cloud Run IAM authentication. To expose the US4 React UI,
set `ALLOW_PUBLIC_AGENT=true` and `UI_ALLOWED_ORIGINS` to its exact HTTPS origin(s)
in `.env` before deployment. Multiple origins are comma-separated. The tool API
stays private. Browser state and sessions
are temporary; export memos to retain them. Multi-user persistent history and
application-level sign-in are outside this demo's scope.

The React connection indicator uses `/api/health`; Cloud Run can intercept reserved
paths such as `/healthz` before they reach the application. If a long-running local
proxy begins returning 401, stop it with Ctrl+C and rerun the proxy command.

## US5 Eval Gate and Observability

The version-controlled [golden set](earnings_research_agent/evals/golden_set.evalset.json)
checks diagnostic tool routing across three prompts. Existing offline US3 tests cover
financial arithmetic, evidence validation, refusals, concurrency, and retries. Extend
these fixtures when fixing regressions; golden changes require normal code review.

Run `make eval` with Vertex AI ADC credentials. This invokes `adk eval` through
`scripts/eval_gate.py`, requires all three results to be `PASSED`, and fails on
missing results, provider errors, timeouts, or failed criteria, even when ADK exits
zero. Tool trajectory must score 1.0, and diagnostic JSON must exactly match the
observed runtime-status tool result (faithfulness score 1.0).
The ADK version is pinned so result parsing has a defined compatibility target.

CI runs this gate for pushes and pull requests and retains `eval-results.log` as
an artifact, including on failure. Configure GitHub repository variables
`GCP_PROJECT_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, and `GCP_EVAL_SERVICE_ACCOUNT`.
Grant the eval identity Vertex AI User and configure Workload Identity Federation
for trusted repository events. Missing credentials fail the job; fork PRs need a
trusted maintainer-run evaluation. Make **Golden ADK eval gate** a required branch
protection check before merging. The Docker build job also depends on this gate.
No deployment was performed as part of this change.

Every ADK invocation, across the coordinator and planner, shares a budget plugin:

| Setting | Default | Meaning |
|---|---:|---|
| `RUN_TOKEN_BUDGET` | 100000 | Maximum cumulative token reservations per invocation |
| `MAX_OUTPUT_TOKENS` | 4096 | Output cap sent with each model request |
| `MAX_MODEL_CALLS` | 8 | Maximum generation attempts, including failed calls |
| `CLOUD_TRACE_ENABLED` | false locally; true on deployment | Export spans to Cloud Trace |

Before generation, the plugin reserves serialized UTF-8 request bytes, maximum
output tokens, and 1024 tokens of overhead. Reservations are conservative for text
and never refunded, even if usage metadata is missing or a provider call fails.
Media and remote caches are refused. Actual provider token totals are recorded
when available, with an additional exhaustion check. Budgets reset on each new
invocation; concurrent requests have separate state. This bounds application
requests and reduces cost exposure; it is not a hard dollar billing quota. Model
pricing, provider tokenization, and provider-side retries can affect billed usage.

Cloud Trace uses OpenTelemetry's batched GCP exporter for both the ADK UI and the
React API's Runner. The React API flushes ended spans after each research run
(including cancellation), before Cloud Run can suspend CPU. The deployment script enables `cloudtrace.googleapis.com` and
grants `roles/cloudtrace.agent` to the runtime service account. For local export,
set `CLOUD_TRACE_ENABLED=true` and `GOOGLE_CLOUD_PROJECT`, then authenticate with
ADC. Message content capture is disabled. Spans include ADK model/tool timing and
`fintrace.tokens.reserved`, `fintrace.tokens.actual` (when available),
`fintrace.model.calls`, and `fintrace.budget.blocked`. For a live check, send a
research request and inspect its invocation/model/tool spans in Google Cloud
Console → Trace Explorer, filtering by the `earnings_research_agent` service.
See the [ADK Cloud Trace documentation](https://adk.dev/observability/cloud-trace/).

**60-second demo:** [Replay the recorded offline terminal demo](docs/demos/us5.cast)
with `asciinema play docs/demos/us5.cast`. It records real budget/gate tests and
ADK CLI usage; it does not show a live cloud eval or exported trace. Regenerate it
with `python scripts/record_us5_demo.py` in the installed project environment.

### Set up the complete eval gate with one command

```bash
./scripts/setup_us5_ci_auth.sh
```

The script defaults to project `first-gcp-project-348710` and repository
`pbpranavk/FinTrace`. It requires `gcloud`, Python 3, GCP IAM/API administration,
and GitHub repository admin access. It installs `gh` through Homebrew if needed
and opens browser sign-in when authentication is missing. Run `--help` for details.

The script checks that the core agent source is already pushed to `main`, enables the
GCP APIs, creates or reuses the eval service account and GitHub identity provider,
and grants Vertex AI and federation permissions. It sets and verifies the three
authentication variables plus `GCP_EVAL_LOCATION` (default `global`) and
`EVAL_ADK_MODEL` (default `gemini-3.5-flash`). Override the model/location with
`EVAL_ADK_MODEL` and `EVAL_VERTEX_LOCATION` environment variables when running it.

It publishes the CI workflow, eval fixtures, config, and custom metric together
in one commit on `main` when they differ, enables the workflow, dispatches an eval-only CI run, and waits up to 20 minutes for a real
passing eval job. Model inference can incur charges. It then creates or updates
its own active ruleset requiring **Golden ADK eval gate** on `main`, bound to the
GitHub App that produced the passing check, without bypass actors. Other branch
rulesets are retained. Subsequent changes to `main` must satisfy the required
check, normally through a pull request. Workflow publication still respects any
protections already present on `main`.

Success is printed only after live evals pass and the required ruleset is read
back and verified. If GitHub plan restrictions, existing branch protections, IAM
permissions, or model access prevent setup, the script exits with an error;
earlier successful changes remain. Fix the reported issue and rerun. The script
can reuse its resources on later runs. If it published a workflow commit, pull it
into your checkout once local changes are committed. Runtime service deployment
and live Cloud Trace verification remain separate from this eval setup.
