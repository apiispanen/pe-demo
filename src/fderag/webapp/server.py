"""FastAPI web application.

Routes:
    GET  /login          login form
    POST /login          authenticate, set session, redirect to /
    POST /logout         clear session
    GET  /               the app (session-gated)
    POST /api/answer     run the pipeline, return answer + full explanation (gated)
    GET  /api/facts      corpus facts for the UI (gated)
    GET  /healthz        liveness, unauthenticated

Every route except /login, /healthz and static assets requires a valid session.
The single-LLM-call guarantee is unchanged: /api/answer calls
``answer_question`` exactly as the CLI does.
"""

from __future__ import annotations

import json as _json
import re as _re
import tempfile
import uuid
from pathlib import Path

import markdown as md
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from ..answer import answer_question, stream_answer
from ..config import SETTINGS
from ..llm import get_client
from ..retrieval_client import RetrievalError, get_retriever
from .auth import User, build_user_store, session_secret
from .paths import STATIC_DIR, TEMPLATES_DIR

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
USERS = build_user_store()

# Bumped when static assets change, appended to their URLs so a browser never
# serves a stale stylesheet or script after an update.
ASSET_V = "19"


# Selectable answer models offered in the UI. Only these are accepted as a
# per-request override, so a bad value can't reach the provider.
ANSWER_MODELS = [
    {"id": "claude-opus-4-8", "label": "Claude Opus 4.8", "note": "most capable"},
    {"id": "claude-sonnet-5", "label": "Claude Sonnet 5", "note": "balanced (default)"},
    {"id": "claude-haiku-4-5-20251001", "label": "Claude Haiku 4.5", "note": "fastest"},
]
# Embedding models — informational. The deployed index is built with bge-small;
# switching genuinely requires a re-index, so this selector is static.
EMBEDDING_MODELS = [
    {"id": "BAAI/bge-small-en-v1.5", "label": "BGE-small v1.5", "note": "384-d · in use", "active": True},
    {"id": "BAAI/bge-base-en-v1.5", "label": "BGE-base v1.5", "note": "768-d · requires re-index"},
    {"id": "text-embedding-3-large", "label": "OpenAI text-embedding-3-large", "note": "3072-d · hosted"},
    {"id": "voyage-3-large", "label": "Voyage-3-large", "note": "hosted · finance-tuned"},
]
_ANSWER_MODEL_IDS = {m["id"] for m in ANSWER_MODELS}

# Staging area for uploaded filings (parsed/previewed; indexing them for search
# is the offline pipeline step). Container-local — fine for a review workflow.
UPLOAD_DIR = Path(tempfile.gettempdir()) / "eliza_uploads"
UPLOAD_DIR.mkdir(exist_ok=True)


def _doc_info(path: Path) -> dict:
    """Parse a staged upload exactly as the corpus loader would, and summarise
    what indexing would extract from it."""
    from ..chunking import chunk_filing
    from ..corpus import parse_filing_text

    raw = path.read_text(encoding="utf-8", errors="replace")
    orig = path.name.split("__", 1)[-1]
    f = parse_filing_text(orig, raw)
    chunks = chunk_filing(f)
    sections = sorted({c.section for c in chunks if c.item})
    return {
        "id": path.name,
        "filename": orig,
        "ticker": f.ticker,
        "company": f.company,
        "form": f.form,
        "fiscal_year": f.fiscal_year,
        "filing_date": f.filing_date,
        "n_chunks": len(chunks),
        "n_sections": len(sections),
        "sections": sections[:12],
        "has_header": bool(f.company or f.cik),
        "kb": round(path.stat().st_size / 1024),
    }


class AskRequest(BaseModel):
    # Defined at module scope: FastAPI resolves body annotations against the
    # module namespace, and `from __future__ import annotations` turns them into
    # strings — a model nested in the app factory becomes an unresolved
    # ForwardRef and every POST fails with HTTP 422.
    question: str = Field(..., min_length=1, max_length=2000)
    total_chunks: int = Field(24, ge=6, le=60)
    model: str | None = Field(None, max_length=80)

EXAMPLES = [
    "What are the primary risk factors facing Apple, Tesla, and JPMorgan, and how do they compare?",
    "How has NVIDIA's revenue and growth outlook changed over the last two years?",
    "What regulatory risks do the major pharmaceutical companies face, and how are they addressing them?",
    "How are the major banks describing credit risk and capital adequacy?",
]


# --------------------------------------------------------------------------
# App factory
# --------------------------------------------------------------------------


def create_app() -> FastAPI:
    app = FastAPI(title="eliza — filing intelligence", version="0.3.0")
    app.add_middleware(SessionMiddleware, secret_key=session_secret(), https_only=False)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # Lazily created, then cached: building/loading a retriever is expensive and
    # should happen once per process, not once per request.
    state: dict[str, object] = {}

    def retriever():
        if "retriever" not in state:
            r = get_retriever(SETTINGS)
            warm = getattr(r, "warmup", None)
            if warm is not None:
                try:
                    warm()
                except Exception:  # a cold index is reported at query time
                    pass
            state["retriever"] = r
        return state["retriever"]

    def client():
        if "client" not in state:
            state["client"] = get_client(SETTINGS)
        return state["client"]

    def facts_cached() -> dict:
        # Corpus facts change only when the index is rebuilt, so cache them.
        # The plan preview hits this on every keystroke-to-ask; a round trip to
        # the remote arm each time would make it feel sluggish.
        if "facts" not in state:
            try:
                state["facts"] = retriever().facts()
            except Exception:
                state["facts"] = {}
        return state["facts"]

    # -- auth helpers ------------------------------------------------------

    def current_user(request: Request) -> User | None:
        username = request.session.get("user")
        return USERS.get(username) if username else None

    def require_user(request: Request) -> User:
        user = current_user(request)
        if user is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return user

    # -- routes: auth ------------------------------------------------------

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request, next: str = "/"):
        if current_user(request):
            return RedirectResponse("/", status_code=303)
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": None, "next": next, "asset_v": ASSET_V},
        )

    @app.post("/login", response_class=HTMLResponse)
    def login_submit(
        request: Request,
        username: str = Form(...),
        password: str = Form(...),
        next: str = Form("/"),
    ):
        user = USERS.authenticate(username.strip(), password)
        if user is None:
            return templates.TemplateResponse(
                "login.html",
                {
                    "request": request,
                    "error": "Invalid username or password.",
                    "next": next,
                    "asset_v": ASSET_V,
                },
                status_code=401,
            )
        request.session["user"] = user.username
        return RedirectResponse(next or "/", status_code=303)

    @app.post("/logout")
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    # -- routes: app -------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        user = current_user(request)
        if user is None:
            return RedirectResponse("/login", status_code=303)
        try:
            facts = retriever().facts()
        except (RetrievalError, FileNotFoundError) as exc:
            facts = {"error": str(exc)}
        c = client()
        return templates.TemplateResponse(
            "app.html",
            {
                "request": request,
                "user": user,
                "examples": EXAMPLES,
                "facts": facts,
                "retriever_location": getattr(retriever(), "location", "unknown"),
                "model": f"{c.provider} / {c.model}",
                "model_ready": not c.provider.startswith("echo"),
                "answer_models": ANSWER_MODELS,
                "embedding_models": EMBEDDING_MODELS,
                "current_model": c.model,
                "asset_v": ASSET_V,
            },
        )

    # -- routes: api -------------------------------------------------------

    @app.post("/api/answer")
    def api_answer(payload: AskRequest, user: User = Depends(require_user)):
        # Only honour a model override that is on the allowlist and matches the
        # active provider (the selector offers Claude models).
        model = payload.model if payload.model in _ANSWER_MODEL_IDS else None
        if model and client().provider != "anthropic":
            model = None
        try:
            result = answer_question(
                payload.question,
                retriever=retriever(),
                client=client(),
                settings=SETTINGS,
                total_chunks=payload.total_chunks,
                model=model,
            )
        except (RetrievalError, FileNotFoundError) as exc:
            raise HTTPException(status_code=503, detail=f"Retrieval unavailable: {exc}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        explanation = result.explanation()
        answer_html = _render_answer(result.answer, explanation["citation_audit"])
        return JSONResponse(
            {
                "question": result.question,
                "answer_markdown": result.answer,
                "answer_html": answer_html,
                "explanation": explanation,
            }
        )

    @app.post("/api/answer/stream")
    def api_answer_stream(payload: AskRequest, user: User = Depends(require_user)):
        # Streamed variant: the answer is sent token-by-token (SSE) so it appears
        # as the model writes rather than after a 15-60s blank wait. Still one call.
        model = payload.model if payload.model in _ANSWER_MODEL_IDS else None
        if model and client().provider != "anthropic":
            model = None

        def sse(obj) -> str:
            return f"data: {_json.dumps(obj)}\n\n"

        def gen():
            try:
                for kind, obj in stream_answer(
                    payload.question, retriever=retriever(), client=client(),
                    settings=SETTINGS, total_chunks=payload.total_chunks, model=model,
                ):
                    if kind == "delta":
                        yield sse({"t": "d", "x": obj})
                    else:
                        ex = obj.explanation()
                        yield sse({
                            "t": "done",
                            "answer_markdown": obj.answer,
                            "answer_html": _render_answer(obj.answer, ex["citation_audit"]),
                            "explanation": ex,
                        })
            except (RetrievalError, FileNotFoundError) as exc:
                yield sse({"t": "error", "detail": f"Retrieval unavailable: {exc}"})
            except Exception as exc:  # surfaced to the client, not swallowed
                yield sse({"t": "error", "detail": str(exc)})

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/plan")
    def api_plan(payload: AskRequest, user: User = Depends(require_user)):
        # Fast, deterministic preview: what the system will do, before any
        # retrieval or model call. Lets the UI show intent instantly while the
        # answer is still being produced.
        from ..planner import plan_query

        plan = plan_query(payload.question, facts_cached(), total_chunks=payload.total_chunks)
        return {"plan": plan.to_dict()}

    @app.post("/api/search")
    def api_search(payload: AskRequest, user: User = Depends(require_user)):
        # The retrieval layer, exposed on its own — no LLM. This is what feeds
        # the single answer call, shown directly so the deterministic half of
        # the RAG is inspectable: ranked filing excerpts with their scores.
        try:
            result = retriever().search(payload.question, total_chunks=payload.total_chunks)
        except (RetrievalError, FileNotFoundError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return result.to_dict()

    @app.get("/api/ontology")
    def api_ontology(user: User = Depends(require_user)):
        if "ontology" not in state:
            try:
                state["ontology"] = retriever().ontology()
            except (RetrievalError, FileNotFoundError) as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        return state["ontology"]

    @app.get("/api/facts")
    def api_facts(user: User = Depends(require_user)):
        try:
            return retriever().facts()
        except (RetrievalError, FileNotFoundError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/eval")
    def api_eval(user: User = Depends(require_user)):
        # Deterministic, LLM-free retrieval metrics. Cached because the numbers
        # only change when the index does — recomputed on the next deploy.
        if "eval" not in state:
            try:
                state["eval"] = retriever().evaluate()
            except (RetrievalError, FileNotFoundError) as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        return state["eval"]

    # -- routes: documents (upload / parse / remove) -----------------------

    @app.get("/api/documents")
    def api_docs_list(user: User = Depends(require_user)):
        staged = []
        for p in sorted(UPLOAD_DIR.glob("*.txt")):
            try:
                staged.append(_doc_info(p))
            except Exception as exc:  # noqa: BLE001
                staged.append({"id": p.name, "filename": p.name.split("__", 1)[-1], "error": str(exc)})
        if "corpus_documents" not in state:
            try:
                state["corpus_documents"] = retriever().documents()
            except (RetrievalError, FileNotFoundError):
                state["corpus_documents"] = []
        return {
            "corpus": state["corpus_documents"],
            "staged": staged,
            "corpus_docs": facts_cached().get("n_docs"),
        }

    @app.post("/api/documents")
    async def api_docs_upload(files: list[UploadFile] = File(...), user: User = Depends(require_user)):
        out = []
        for uf in files[:20]:
            name = uf.filename or "upload.txt"
            if not name.lower().endswith(".txt"):
                out.append({"filename": name, "error": "Only .txt filings are supported."})
                continue
            raw = await uf.read()
            if len(raw) > 8_000_000:
                out.append({"filename": name, "error": "File too large (>8 MB)."})
                continue
            safe = _re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120]
            dest = UPLOAD_DIR / f"{uuid.uuid4().hex[:8]}__{safe}"
            dest.write_bytes(raw)
            try:
                out.append(_doc_info(dest))
            except Exception as exc:  # noqa: BLE001
                out.append({"id": dest.name, "filename": name, "error": str(exc)})
        return {"uploaded": out}

    @app.delete("/api/documents/{doc_id}")
    def api_docs_delete(doc_id: str, user: User = Depends(require_user)):
        p = UPLOAD_DIR / Path(doc_id).name   # .name guards against path traversal
        if p.exists() and p.parent == UPLOAD_DIR:
            p.unlink()
        return {"ok": True}

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "app": "filing-intelligence"}

    return app


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

_MD = md.Markdown(extensions=["tables", "fenced_code", "sane_lists"])


def _render_answer(answer_md: str, audit: dict) -> str:
    """Markdown answer to HTML, with [Sn] tags turned into clickable citations."""
    _MD.reset()
    html = _MD.convert(answer_md or "")
    invalid = set(audit.get("invalid_citations", []))

    import re

    def repl(m: "re.Match[str]") -> str:
        tag = f"S{m.group(1)}"
        cls = "cite cite-bad" if tag in invalid else "cite"
        title = "No matching excerpt!" if tag in invalid else f"Jump to source {tag}"
        return f'<a href="#src-{tag}" class="{cls}" data-src="{tag}" title="{title}">{tag}</a>'

    return re.sub(r"\[S(\d+)\]", repl, html)


app = create_app()
