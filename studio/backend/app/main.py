"""GET-only localhost historical-data API. Never imports an inference backend."""
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from .records import Records, SAFE_ID

ROOT = Path(__file__).resolve().parents[3]


def create_app(root=ROOT):
    app = FastAPI(title="HandoffForge Studio", docs_url=None, redoc_url=None, openapi_url=None)
    records = Records(root)
    app.state.records = records
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:5173","http://localhost:5173"], allow_methods=["GET"], allow_headers=["Accept","Content-Type"])

    @app.middleware("http")
    async def inspection_only(request: Request, call_next):
        if request.method not in {"GET","HEAD","OPTIONS"}:return JSONResponse({"detail":"Studio is read-only"},status_code=405)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        return response

    def run(run_id):
        try:return records.run(run_id)
        except KeyError:raise HTTPException(404,"Recorded run not found")
        except (OSError,ValueError,TypeError):raise HTTPException(400,"Invalid or unsupported recorded run")

    @app.get("/api/health")
    def health():return {"status":"ok","mode":"read-only","no_inference":True,"version":"0.1.0"}
    @app.get("/api/overview")
    def overview():return records.overview()
    @app.get("/api/runs")
    def runs():return records.run_list()
    @app.get("/api/runs/{run_id}")
    def detail(run_id: str):return run(run_id)
    @app.get("/api/runs/{run_id}/events")
    def events(run_id: str):return run(run_id)["events"]
    @app.get("/api/runs/{run_id}/agents/{role}")
    def agent(run_id: str,role: str):
        value=run(run_id)["agents"].get(role)
        if value is None:raise HTTPException(404,"Unknown runtime agent")
        return value
    @app.get("/api/protocols")
    def protocols():return records.protocols()
    @app.get("/api/experiments")
    def experiments():return records.experiments()
    @app.get("/api/experiments/{experiment_id}")
    def experiment(experiment_id: str):
        if not SAFE_ID.fullmatch(experiment_id):raise HTTPException(400,"Invalid identifier")
        value=next((x for x in records.experiments() if x['id']==experiment_id),None)
        if value is None:raise HTTPException(404,"Experiment not found")
        return value

    # Serves only a built UI, never a generic project file browser.
    dist=ROOT/"studio/frontend/dist"
    @app.get("/{path:path}")
    def frontend(path: str):
        if path.startswith("api/"):raise HTTPException(404,"Unknown read-only endpoint")
        target=(dist/path).resolve()
        if not target.is_relative_to(dist.resolve()) or any(p.startswith('.') for p in Path(path).parts):raise HTTPException(404)
        if target.is_file():return FileResponse(target)
        if path=="" and (dist/"index.html").is_file():return FileResponse(dist/"index.html")
        raise HTTPException(404,"Build the frontend or use the Vite development URL")
    return app


app=create_app()
