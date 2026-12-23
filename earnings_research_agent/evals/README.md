# Agent evaluations

`golden_set.evalset.json` is the maintained CI regression set. `smoke.evalset.json`
is retained for a quick individual diagnostic. Both use ADK's EvalSet schema.

Run `make eval` with Vertex AI ADC credentials. The wrapper invokes `adk eval`
and checks that every case passed, because a zero CLI exit status alone does not
establish passing criteria. The gate uses exact tool trajectory (1.0) and runtime-status faithfulness (1.0)
from `test_config.json`. Prompts request JSON; the custom metric compares every
reported field and value with the observed tool result. JSON key order and
whitespace are ignored. Missing fields, invented values, wrong types, absent tool
evidence, and non-JSON responses fail. No model judge or prose-overlap threshold
is used. The reference JSON illustrates the default CI settings; evidence from
the actual tool call remains authoritative for model/location overrides.

Add a stable case for each diagnostic routing regression. Financial correctness
and refusal regressions belong in the offline evidence-engine tests until a
versioned, deterministic backend dataset is available for live financial evals.
See the root README for GitHub federation, token limits, telemetry and demo replay.
