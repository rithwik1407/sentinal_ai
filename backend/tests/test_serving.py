"""The backend serves the built dashboard on the same port as the API (no Docker, no nginx)."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def dist(tmp_path):
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<!doctype html><title>Sentinel</title><div id=root></div>")
    (d / "assets" / "app.js").write_text("console.log('sentinel')")
    (d / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("do not serve")
    return d


def make(make_container, dist, serve=True):
    settings = Settings(gemini_api_key=None, rate_limit_per_minute=1000, frontend_dist=str(dist), serve_frontend=serve)
    c = make_container(settings=settings)
    tc = TestClient(create_app(settings, container=c, start_background=False))
    tc.__enter__()
    return tc


def test_dashboard_and_api_on_one_port(make_container, dist):
    tc = make(make_container, dist)
    root = tc.get("/")
    assert root.status_code == 200 and "<div id=root>" in root.text
    deep = tc.get("/incidents/INC-123456")  # client-side route survives a reload
    assert deep.status_code == 200 and "<div id=root>" in deep.text
    assert tc.get("/assets/app.js").text == "console.log('sentinel')"
    assert tc.get("/favicon.svg").text == "<svg/>"
    assert tc.get("/api/tools").headers["content-type"].startswith("application/json")
    assert tc.get("/health").json() == {"status": "ok"}
    assert tc.get("/metrics").status_code == 200
    assert tc.get("/openapi.json").status_code == 200


def test_unknown_api_paths_stay_json_404(make_container, dist):
    tc = make(make_container, dist)
    r = tc.get("/api/does-not-exist")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_no_path_traversal(make_container, dist):
    tc = make(make_container, dist)
    r = tc.get("/..%2Fsecret.txt")
    assert "do not serve" not in r.text


def test_api_only_when_no_build(make_container, tmp_path):
    tc = make(make_container, tmp_path / "missing")
    assert tc.get("/").status_code == 404
    assert tc.get("/api/tools").status_code == 200


@pytest.mark.parametrize("given,expected", [
    ("postgres://u:p@host:5432/db", "postgresql+psycopg://u:p@host:5432/db"),
    ("postgresql://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
    ("postgresql+psycopg://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
    ("sqlite:///./sentinel.db", "sqlite:///./sentinel.db"),
])
def test_database_url_normalised_for_hosting_providers(given, expected):
    assert Settings(database_url=given).database_url == expected
