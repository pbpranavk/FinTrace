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
