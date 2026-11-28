import hmac
import os
from pathlib import Path
from contextlib import asynccontextmanager, closing
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from accounts import course_account, router as accounts_router
from course_config import COURSE_ID, COURSE_NAME, DOCUMENTS, INSTRUCTOR, TOPICS
from engine import LOCK, answer, connect, dashboard, seed_demo_evidence
from local_backend import shutdown as shutdown_local_model
from model_types import TutorError
from private_bank import PROBLEM
from retrieval import DOCUMENTS as INDEXED_DOCUMENTS
from tutor_model import check_connection, settings

ROOT = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app):
    try:
        yield
    finally:
        shutdown_local_model()


app = FastAPI(title="Smart Zajel · Data Structures", version="0.5.0", lifespan=lifespan)
app.include_router(accounts_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


ChatId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class Chat(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    session_id: ChatId = "chat-1"
    activity: str = "course"
    document: str | None = None


class Clarification(BaseModel):
    topic: str
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1500)]


class Policy(BaseModel):
    max_hint: int = Field(ge=1, le=3)


def authorize(x_instructor_token: str = Header(default="")):
    token = os.getenv("INSTRUCTOR_TOKEN")
    if not token or not hmac.compare_digest(x_instructor_token.encode("utf-8"), token.encode("utf-8")):
        raise HTTPException(403, "Instructor token required")


@app.exception_handler(TutorError)
async def tutor_error(request: Request, error: TutorError):
    detail = {"code": error.code, "message": str(error)}
    if error.provider_code:
        detail["provider_code"] = error.provider_code
    headers = {}
    if error.retry_after is not None:
        headers["Retry-After"] = str(error.retry_after)
    return JSONResponse(status_code=error.status, content={"detail": detail}, headers=headers)


@app.get("/", response_class=HTMLResponse)
def index():
    return (ROOT / "index.html").read_text(encoding="utf-8")


@app.get("/api/health")
def health():
    provider, model, configured = settings()
    return {
        "status": "ready", "course_id": COURSE_ID,
        "model_configured": configured,
        "model": model, "provider": provider,
    }


@app.post("/api/model/check", dependencies=[Depends(course_account)])
def model_check():
    return {"status": "connected", "model": check_connection()}


@app.get("/api/course", dependencies=[Depends(course_account)])
def course():
    return {
        "id": COURSE_ID, "name": COURSE_NAME, "instructor": INSTRUCTOR,
        "lesson": "Introduction and Linked Lists",
        "documents": INDEXED_DOCUMENTS,
        "topics": [{"id": key, "label": label} for key, (label, _) in TOPICS.items()],
        "assignment": {key: PROBLEM[key] for key in ("id", "title", "statement")},
    }


@app.get("/api/slides/{document_id}", dependencies=[Depends(course_account)])
def slides(document_id: str):
    if document_id not in DOCUMENTS:
        raise HTTPException(404, "Unknown lecture document")
    filename = DOCUMENTS[document_id]["filename"]
    return FileResponse(
        ROOT / "slides" / filename,
        media_type="application/pdf",
        filename=filename,
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store"},
    )


@app.post("/api/chat")
def chat(req: Chat, account=Depends(course_account)):
    if req.activity not in ("course", "homework"):
        raise HTTPException(400, "Invalid activity")
    if req.document is not None and req.document not in DOCUMENTS:
        raise HTTPException(400, "Unknown lecture document")
    return answer(f"account:{account['id']}", req.message, req.session_id, req.activity, req.document)


INSTRUCTOR_ACCESS = [Depends(course_account), Depends(authorize)]


@app.get("/api/instructor/dashboard", dependencies=INSTRUCTOR_ACCESS)
def stats():
    return dashboard()


@app.post("/api/instructor/demo-evidence", dependencies=INSTRUCTOR_ACCESS)
def demo_evidence():
    seed_demo_evidence()
    return {"status": "seeded"}


@app.post("/api/instructor/clarifications", dependencies=INSTRUCTOR_ACCESS)
def clarify(req: Clarification):
    if req.topic not in TOPICS:
        raise HTTPException(400, "Unknown topic")
    with LOCK, closing(connect()) as db, db:
        result = db.execute("INSERT INTO clarification(topic,text) VALUES(?,?)",
                            (req.topic, req.text))
        return {"id": result.lastrowid, "status": "published"}


@app.put("/api/instructor/policy", dependencies=INSTRUCTOR_ACCESS)
def policy(req: Policy):
    with LOCK, closing(connect()) as db, db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('max_hint',?)", (str(req.max_hint),))
    return {"max_hint": req.max_hint}
