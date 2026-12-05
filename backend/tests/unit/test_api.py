from fastapi.testclient import TestClient

from vbinge.api.app import create_app


def test_healthz_and_request_id():
    c = TestClient(create_app())
    r = c.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers["x-request-id"].startswith("req_")
    assert c.get("/healthz", headers={"x-request-id": "abc"}).headers["x-request-id"] == "abc"
