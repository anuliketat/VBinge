import json
from pathlib import Path

from vbinge.api.app import create_app

COMMITTED = Path(__file__).parents[3] / "apps" / "web" / "openapi.json"


def test_committed_openapi_schema_is_current():
    """If this fails the API changed without `make openapi`, so the web client types are stale."""
    assert json.loads(COMMITTED.read_text()) == json.loads(json.dumps(create_app().openapi()))
