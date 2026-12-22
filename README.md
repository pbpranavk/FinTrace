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
