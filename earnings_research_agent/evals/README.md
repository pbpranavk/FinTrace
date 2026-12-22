# Agent Evaluations

Evaluation sets follow Google ADK's `.evalset.json` schema.

## Run Locally

```bash
make eval
```

Or invoke ADK directly:

```bash
adk eval earnings_research_agent \
  earnings_research_agent/evals/smoke.evalset.json \
  --config_file_path=earnings_research_agent/evals/test_config.json \
  --print_detailed_results
```
