"""Entry point: reads the settings and starts the server.

    make mock    mock mode: no keys, no network
    make live    live mode: needs the two keys in .env
    PUBLIC_DEPLOY=1  the public demo on Cloud Run: live mode plus the protections
                     in backend/api/public_demo.py. Keys come from Secret Manager.

This is the ONLY file that reads environment variables (see `read_settings`).
In live mode the keys come from .env. They are handed to the two API clients and
are never printed, logged or sent to the browser. In mock mode .env is not opened.
"""

import os
import sys
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from backend.api.public_demo import PublicDemo, RateLimit
from backend.api.routes import PUBLIC_DIR, AppConfig, create_app
from backend.mock import MOCK_TIMING, MockRunta, mock_extract
from backend.planning.extract import DEFAULT_MODEL, ClaudeExtractor, make_claude_client
from backend.runta.client import RuntaClient
from backend.runta.flow import LIVE_TIMING
from backend.runta.launch_store import MemoryLaunchStore, make_firestore_launch_store
from backend.runta.ledger import Caps, MemoryLedger, make_firestore_ledger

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
    # Only for the public deploy (PUBLIC_DEPLOY=1). See public_deploy_config.
    public_deploy: bool


# The public demo's launch limits. Frank chose them on 2026-12-07; 15 a day so others can try it. (The chat and
# access-code rate limits are in public_deploy_config: each RateLimit keeps its own counters.)
PUBLIC_CAPS = Caps(per_day=15, total=50)
PUBLIC_DELETE_AFTER = timedelta(minutes=30)


def read_settings() -> Settings:
    """Reads every setting from the environment, in one place."""
    mock_mode = os.environ.get("MOCK_MODE") == "1"
    public_deploy = os.environ.get("PUBLIC_DEPLOY") == "1"
    if not mock_mode and not public_deploy:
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
        public_deploy=public_deploy,
    )


def public_deploy_config(settings: Settings) -> AppConfig:
    """Live mode plus the public deploy's protections, from the environment Cloud Run gives us.

    ALLOWED_ORIGIN      the Vercel address, e.g. https://runta-tailor.vercel.app
    LAUNCH_ACCESS_CODE  the code "Create agent" asks for      (from Secret Manager)
    CLEANUP_TOKEN       what Cloud Scheduler sends to clean up (from Secret Manager)
    LAUNCH_ENABLED      the kill switch: 0 refuses every launch (default 1)
    STORAGE             where the ledger and the launches are kept: "firestore"
                        (default) or "memory" (only to try the public mode locally)
    """
    missing = [name for name in ("ALLOWED_ORIGIN", "LAUNCH_ACCESS_CODE", "CLEANUP_TOKEN") if not os.environ.get(name)]
    if missing:
        sys.exit(f"The public deploy needs these settings: {', '.join(missing)}")

    storage = os.environ.get("STORAGE", "firestore")
    if storage not in ("firestore", "memory"):
        sys.exit(f'STORAGE must be "firestore" or "memory", not {storage!r}')
    if storage == "memory":
        ledger, launch_store = MemoryLedger(), MemoryLaunchStore()
    else:
        ledger, launch_store = make_firestore_ledger(), make_firestore_launch_store()

    public_demo = PublicDemo(
        allowed_origin=os.environ["ALLOWED_ORIGIN"].rstrip("/"),
        access_code=os.environ["LAUNCH_ACCESS_CODE"],
        cleanup_token=os.environ["CLEANUP_TOKEN"],
        launch_enabled=os.environ.get("LAUNCH_ENABLED", "1") != "0",
        caps=PUBLIC_CAPS,
        delete_after=PUBLIC_DELETE_AFTER,
        ledger=ledger,
        chat_limit=RateLimit(per_minute=10, per_day=300),
        code_attempts=RateLimit(per_minute=5, per_day=50),
    )
    return replace(live_config(settings), public_demo=public_demo, launch_store=launch_store)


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
        # No network in mock mode: any well-formed repo link is taken as it is.
        check_repo=lambda repo: repo,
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
    settings = read_settings()
    if settings.public_deploy:
        # Cloud Run: no page here (Vercel serves it), and it must listen on every
        # address, or nothing can reach it. Never mock: the public demo is live on
        # purpose (Frank, 2026-12-07).
        config = public_deploy_config(settings)
        host = "0.0.0.0"
        banner = f"Runta Tailor public API on port {settings.port}  [LIVE mode, public demo protections on]"
    else:
        problem = page_build_problem(FRONTEND_DIR, PUBLIC_DIR)
        if problem:
            sys.exit(problem)
        config = mock_config(settings) if settings.mock_mode else live_config(settings)
        # 127.0.0.1 only: the server is not reachable from other machines.
        host = "127.0.0.1"
        mode = "MOCK mode (no network calls)" if config.mock_mode else "LIVE mode (calls Runta and Anthropic)"
        banner = f"Runta Tailor: http://localhost:{settings.port}  [{mode}]"

    print(banner)
    # log_level "warning" keeps request lines (and so user input) out of the log.
    uvicorn.run(create_app(config), host=host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
