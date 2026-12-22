"""Exercise real HTTP routing without cloud clients."""

import base64
import json
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from fintrace_pipeline.config import PipelineSettings
from fintrace_pipeline.models import IngestionResult
from fintrace_pipeline.worker_app import create_worker_app


def test_pubsub_push_reaches_pipeline_without_query_parameters():
    pipeline = MagicMock()
    pipeline.run.return_value = IngestionResult(ticker="AAPL", cik="0000320193")
    client = TestClient(create_worker_app(PipelineSettings(), pipeline=pipeline))
    data = base64.b64encode(json.dumps({"ticker": "AAPL"}).encode()).decode()

    response = client.post("/pubsub/ingest", json={"message": {"data": data}})

    assert response.status_code == 200, response.text
    assert response.json()["ticker"] == "AAPL"
    assert pipeline.run.call_args.args[0].ticker == "AAPL"


def test_pubsub_rejects_non_object_body():
    pipeline = MagicMock()
    client = TestClient(create_worker_app(PipelineSettings(), pipeline=pipeline))

    response = client.post("/pubsub/ingest", json=[])

    assert response.status_code == 400
    pipeline.run.assert_not_called()
