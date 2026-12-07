"""Entry point: reads the settings and starts the server.

    make mock    mock mode: no keys, no network
    make live    live mode: needs the two keys in .env

This is the ONLY file that reads environment variables (see `read_settings`).
In live mode the keys come from .env. They are handed to the two API clients and
are never printed, logged or sent to the browser. In mock mode .env is not opened.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from backend.api.routes import PUBLIC_DIR, AppConfig, create_app
from backend.mock import MOCK_TIMING, MockRunta, mock_extract
from backend.planning.extract import DEFAULT_MODEL, ClaudeExtractor, make_claude_client
from backend.runta.client import RuntaClient
from backend.runta.flow import LIVE_TIMING

FRONTEND_DIR = PUBLIC_DIR.parent / "frontend"
BUILD_COMMAND = "make build"


@dataclass(frozen=True)
class Settings:
    """Every setting the server takes from outside. .env.example documents each one."""

    mock_mode: bool
    mock_no_provider: bool
    port: int
    runta_api_key: str | None
    anthropic_api_key: str | None
    # The model that reads the chat (extraction only). Haiku unless ANTHROPIC_MODEL says otherwise.
    anthropic_model: str
    runta_base_url: str
    runta_dashboard_url: str


def read_settings() -> Settings:
    """Reads every setting from the environment, in one place."""
    mock_mode = os.environ.get("MOCK_MODE") == "1"
    if not mock_mode:
        load_dotenv()  # copies the values in .env into this process's environment
    return Settings(
        mock_mode=mock_mode,
        mock_no_provider=os.environ.get("MOCK_NO_PROVIDER") == "1",
        port=int(os.environ.get("PORT", "5178")),
        runta_api_key=os.environ.get("RUNTA_API_KEY"),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY"),
        anthropic_model=os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL,
        runta_base_url=os.environ.get("RUNTA_BASE_URL", "https://api.runta.com"),
        runta_dashboard_url=os.environ.get("RUNTA_DASHBOARD_URL", "https://dashboard.runta.com"),
    )


def live_config(settings: Settings) -> AppConfig:
    if not settings.runta_api_key or not settings.anthropic_api_key:
        # Say which names are expected, never the values.
        sys.exit(
            "Live mode needs RUNTA_API_KEY and ANTHROPIC_API_KEY in .env (see .env.example).\n"
            "To run without any keys, use: make mock"
        )
    runta = RuntaClient(settings.runta_base_url, settings.runta_api_key)
    return AppConfig(
        mock_mode=False,
        create_runta=lambda: runta,
        extract=ClaudeExtractor(make_claude_client(settings.anthropic_api_key), settings.anthropic_model),
        timing=LIVE_TIMING,
        dashboard_url=settings.runta_dashboard_url,
    )


def mock_config(settings: Settings) -> AppConfig:
    # MOCK_NO_PROVIDER=1 demonstrates the "add a model provider first" screen.
    has_provider = not settings.mock_no_provider
    return AppConfig(
        mock_mode=True,
        create_runta=lambda: MockRunta(has_provider=has_provider),
        extract=mock_extract,
        timing=MOCK_TIMING,
        dashboard_url=settings.runta_dashboard_url,
    )


def page_build_problem(frontend_dir: Path, public_dir: Path) -> str | None:
    """Returns what is wrong with the built page, or None when it is up to date.

    The backend serves the BUILT page in public/, not the React source. Without
    this check, editing the source and forgetting to rebuild would quietly serve
    the old page, which is easy to miss right before a demo.
    """
    built_page = public_dir / "assets" / "app.js"
    if not built_page.exists():
        return f"The page has not been built yet. Run:  {BUILD_COMMAND}"

    source_files = [frontend_dir / "index.html", *(frontend_dir / "src").rglob("*.*")]
    # Test files are not part of the built page, so editing one needs no rebuild.
    page_files = [file for file in source_files if file.is_file() and ".test." not in file.name]
    newest_source_change = max(file.stat().st_mtime for file in page_files)
    if newest_source_change > built_page.stat().st_mtime:
        return f"The page source changed after the last build. Run:  {BUILD_COMMAND}"
    return None


def main() -> None:
    problem = page_build_problem(FRONTEND_DIR, PUBLIC_DIR)
    if problem:
        sys.exit(problem)

    settings = read_settings()
    config = mock_config(settings) if settings.mock_mode else live_config(settings)
    mode = "MOCK mode (no network calls)" if config.mock_mode else "LIVE mode (calls Runta and Anthropic)"
    print(f"Runta Tailor: http://localhost:{settings.port}  [{mode}]")
    # 127.0.0.1 only: the server is not reachable from other machines.
    # log_level "warning" keeps request lines (and so user input) out of the log.
    uvicorn.run(create_app(config), host="127.0.0.1", port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
