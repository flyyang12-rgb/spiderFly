"""SpiderFly 应用、接口与页面入口组装。"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.convertors import PathConvertor, register_url_convertor

from . import ai_agent, maintenance, task_versions
from .api import auth, users, audit, apps, overview, settings, tasks, executions, hosts, schedules, local_automations
from .api import project_versions, my_automations, yingdao_desktop, issue_resolutions, issue_recoveries, ego_profiles, local_t3
from .api import repair_exchange
from .services import runtime


app = FastAPI(
    title="SpiderFly",
    version="0.2.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.on_event("startup")(runtime.startup)
app.on_event("shutdown")(runtime.shutdown)
for router in (
    ai_agent.router, maintenance.router, task_versions.router, project_versions.router,
    settings.router, auth.router, users.router, audit.router, apps.router, yingdao_desktop.router,
    overview.router, tasks.router, executions.router, hosts.router, schedules.router,
    local_automations.router, my_automations.router, issue_resolutions.router, issue_recoveries.router,
    ego_profiles.router, local_t3.router, repair_exchange.router,
):
    app.include_router(router)


FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    # Exclude API paths from the GET fallback so missing POST endpoints return 404, not 405.
    class FrontendPath(PathConvertor):
        regex = "(?!api/).*"

    register_url_convertor("frontend_path", FrontendPath())

    @app.get("/{path:frontend_path}", include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        requested = (FRONTEND_DIST / path).resolve()
        if requested.is_file() and FRONTEND_DIST.resolve() in requested.parents:
            return FileResponse(requested, headers={"Cache-Control": "no-store"} if requested.suffix == ".html" else None)
        return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-store"})
