"""Local dashboard at http://127.0.0.1:8765: history, queue, stats, paste
box and CSV import. Only listens on localhost."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..content import TemplateError
from ..models import EmailRecord, EnqueueResult, Stats, Status
from ..parsing import parse_text
from ..service import Mailer

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


class SendRequest(BaseModel):
    text: str
    template: str | None = None
    campaign: str | None = None
    force: bool = False


class ImportRequest(BaseModel):
    csv: str
    template: str | None = None
    campaign: str | None = None
    force: bool = False


class PreviewRequest(BaseModel):
    text: str
    template: str | None = None


class PauseRequest(BaseModel):
    paused: bool


def create_app(mailer: Mailer) -> FastAPI:
    app = FastAPI(title="Mailer", docs_url="/api/docs", redoc_url=None)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/stats", response_model=Stats)
    def stats():
        return mailer.stats()

    @app.get("/api/templates")
    def templates():
        return {
            "default": mailer.settings.default_template,
            "templates": [{"id": t.id, "title": t.title} for t in mailer.templates()],
        }

    @app.get("/api/emails", response_model=list[EmailRecord])
    def emails(status: Status | None = None, q: str | None = None, limit: int = 500):
        return mailer.history(status, q, limit)

    @app.post("/api/emails", response_model=list[EnqueueResult])
    def send(req: SendRequest):
        results = mailer.enqueue_text(req.text, req.template, req.campaign, req.force)
        if not results:
            raise HTTPException(400, "No email address found")
        return results

    @app.post("/api/import", response_model=list[EnqueueResult])
    def import_csv(req: ImportRequest):
        try:
            return mailer.enqueue_csv(req.csv, req.template, req.campaign, req.force)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/preview")
    def preview(req: PreviewRequest):
        recipients = parse_text(req.text)
        if not recipients:
            raise HTTPException(400, "No email address found")
        return _preview(recipients[0], req.template)

    @app.get("/api/emails/{id}/preview")
    def preview_record(id: int):
        rec = mailer.store.get(id)
        if not rec:
            raise HTTPException(404, "Not found")
        from ..models import Recipient
        r = Recipient(email=rec.email, name=rec.name, company=rec.company, extra=rec.extra)
        return _preview(r, rec.template)

    def _preview(recipient, template):
        try:
            c = mailer.preview(recipient, template)
        except TemplateError as e:
            raise HTTPException(400, str(e))
        return {"to": recipient.model_dump(), "subject": c.subject, "body": c.body_text,
                "attachments": [p.name for p in c.attachments]}

    @app.post("/api/emails/{id}/cancel")
    def cancel(id: int):
        if not mailer.cancel(id):
            raise HTTPException(409, "Only queued emails can be cancelled")
        return {"ok": True}

    @app.post("/api/emails/{id}/retry")
    def retry(id: int):
        if not mailer.retry(id):
            raise HTTPException(409, "Only failed or cancelled emails can be retried")
        return {"ok": True}

    @app.post("/api/pause")
    def pause(req: PauseRequest):
        mailer.set_paused(req.paused)
        return {"paused": mailer.paused}

    return app


def start_in_thread(mailer: Mailer) -> str:
    """Run the dashboard in a background thread; returns its URL."""
    import uvicorn

    cfg = mailer.settings.dashboard
    config = uvicorn.Config(create_app(mailer), host=cfg.host, port=cfg.port,
                            log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # only allowed on the main thread
    threading.Thread(target=server.run, name="mailer-dashboard", daemon=True).start()
    return f"http://{cfg.host}:{cfg.port}"
