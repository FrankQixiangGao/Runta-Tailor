"""The start-up check that stops the backend from serving a stale page."""

import os

from backend.server import page_build_problem, read_settings


def make_project(tmp_path, source_time: float, build_time: float | None):
    """A tiny pretend project: one source file, and a built page unless build_time is None."""
    frontend, public = tmp_path / "frontend", tmp_path / "public"
    (frontend / "src").mkdir(parents=True)
    (frontend / "index.html").write_text("<html>")
    (frontend / "src" / "App.tsx").write_text("source")
    for file in (frontend / "index.html", frontend / "src" / "App.tsx"):
        os.utime(file, (source_time, source_time))
    if build_time is not None:
        (public / "assets").mkdir(parents=True)
        (public / "assets" / "app.js").write_text("built")
        os.utime(public / "assets" / "app.js", (build_time, build_time))
    return frontend, public


def test_no_problem_when_the_build_is_newer_than_the_source(tmp_path):
    assert page_build_problem(*make_project(tmp_path, source_time=1000, build_time=2000)) is None


def test_missing_build_is_reported(tmp_path):
    assert "has not been built" in page_build_problem(*make_project(tmp_path, source_time=1000, build_time=None))


def test_source_edited_after_the_build_is_reported(tmp_path):
    assert "changed after the last build" in page_build_problem(*make_project(tmp_path, source_time=3000, build_time=2000))


def test_editing_only_a_test_file_needs_no_rebuild(tmp_path):
    frontend, public = make_project(tmp_path, source_time=1000, build_time=2000)
    test_file = frontend / "src" / "App.test.tsx"
    test_file.write_text("a test")
    os.utime(test_file, (3000, 3000))
    assert page_build_problem(frontend, public) is None


def test_the_model_comes_from_anthropic_model_and_defaults_to_haiku(monkeypatch):
    monkeypatch.setenv("MOCK_MODE", "1")  # so .env is not read
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    assert read_settings().anthropic_model == "claude-haiku-5-5"
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    assert read_settings().anthropic_model == "claude-sonnet-5-5"
