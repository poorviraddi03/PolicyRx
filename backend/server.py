from __future__ import annotations

import asyncio
import json
import os
import queue
import tempfile
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from backend.core import (
    DEFAULT_DRUG,
    DEFAULT_YEAR,
    compare_rules,
    configure_logging,
    get_drugs_registry,
    get_history,
    get_leaderboard,
    get_payers_status,
    get_score_breakdown,
    health_summary,
    ingest_pdf,
    init_db,
    rag_query,
)


ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_PATH = ROOT_DIR / "frontend" / "index.html"

app = FastAPI(title="PolicyRx", version="1.0.0")


class QueryRequest(BaseModel):
    question: str
    drug: str = DEFAULT_DRUG
    payer: str | None = None


@app.on_event("startup")
def on_startup() -> None:
    configure_logging()
    init_db()


@app.get("/")
async def index() -> FileResponse:
    if not FRONTEND_PATH.exists():
        raise HTTPException(status_code=404, detail="frontend/index.html not found")
    return FileResponse(FRONTEND_PATH)


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    return health_summary()


@app.post("/api/ingest")
async def ingest_stream(
    file: UploadFile = File(...),
    payer: str = Form(...),
    year: int = Form(DEFAULT_YEAR),
) -> StreamingResponse:
    suffix = Path(file.filename or "upload.pdf").suffix or ".pdf"
    prefix = f"{Path(file.filename or payer).stem[:32]}_"
    with tempfile.NamedTemporaryFile(delete=False, prefix=prefix, suffix=suffix) as tmp:
        temp_path = Path(tmp.name)
        temp_path.write_bytes(await file.read())

    event_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def worker() -> None:
        try:
            def callback(event: dict[str, Any]) -> None:
                event_queue.put(event)

            ingest_pdf(str(temp_path), payer_slug=payer, policy_year=year, progress_callback=callback)
        except Exception as exc:
            event_queue.put(
                {
                    "stage": "ingest",
                    "status": "error",
                    "message": str(exc),
                    "duration_ms": None,
                    "details": {},
                }
            )
        finally:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            event_queue.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_generator():
        while True:
            event = await asyncio.to_thread(event_queue.get)
            if event is None:
                break
            yield f"data: {json.dumps(event)}\n\n"

    headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    return StreamingResponse(event_generator(), media_type="text/event-stream", headers=headers)


@app.get("/api/compare")
async def api_compare(drug: str = DEFAULT_DRUG) -> JSONResponse:
    return JSONResponse(compare_rules(drug))


@app.post("/api/query")
async def api_query(payload: QueryRequest) -> JSONResponse:
    try:
        result = rag_query(payload.question, drug=payload.drug, payer=payload.payer)
        return JSONResponse(result)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/history")
async def api_history(payer: str | None = None, drug: str = DEFAULT_DRUG) -> JSONResponse:
    return JSONResponse(get_history(payer=payer, drug=drug))


@app.get("/api/leaderboard")
async def api_leaderboard(drug: str = DEFAULT_DRUG) -> JSONResponse:
    return JSONResponse(get_leaderboard(drug))


@app.get("/api/payers")
async def api_payers() -> JSONResponse:
    return JSONResponse(get_payers_status())


@app.get("/api/drugs")
async def api_drugs() -> JSONResponse:
    return JSONResponse(get_drugs_registry())


@app.get("/api/score/{payer}/{drug}")
async def api_score(payer: str, drug: str) -> JSONResponse:
    result = get_score_breakdown(payer, drug)
    if not result:
        raise HTTPException(status_code=404, detail="Score not found")
    return JSONResponse(result)
