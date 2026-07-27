"""The retrieval arm, deployed on Modal.

Design note — why retrieval is remote but the LLM call is not:

* The index is the stateful, expensive part. Putting it behind a service means
  it is built once and shared, rather than rebuilt on every analyst's laptop.
  Re-indexing on a new filing drop becomes a deploy, not a fleet-wide chore.
* Keeping the LLM call in the client keeps the one-call constraint auditable in
  a single, obvious place, and lets a client repoint the answer model at their
  own infrastructure without redeploying retrieval.

The index lives on a Modal Volume, so updating the corpus never rebuilds the
image. The container caches the loaded index in a module global, so only a cold
start pays the load cost.

Deploy:
    modal volume create fde-rag-index
    modal volume put fde-rag-index ./data/index /index
    modal secret create fde-rag-auth RETRIEVAL_TOKEN=<some-random-string>
    modal deploy modal_app.py
"""

# NOTE: deliberately NOT using `from __future__ import annotations` here.
# FastAPI resolves endpoint annotations at route-registration time; as strings
# they become unresolved ForwardRefs, the request body is misread as a query
# parameter, and every POST fails with HTTP 422.

import os
from typing import Any, Optional

import modal
from pydantic import BaseModel, Field


class SearchRequest(BaseModel):
    """Declared at module scope on purpose.

    ``from __future__ import annotations`` turns every annotation into a string,
    and FastAPI resolves those against the *module* namespace. A model defined
    inside the endpoint factory is invisible there, so the body parameter gets
    misread as a query parameter and every request fails with HTTP 422.
    """

    question: str = Field(..., min_length=1, max_length=2000)
    total_chunks: int = Field(24, ge=1, le=120)


APP_NAME = "fde-rag-retrieval"
VOLUME_NAME = "fde-rag-index"
INDEX_MOUNT = "/index"

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "rank-bm25==0.2.2",
        "sentence-transformers==3.3.1",
        "numpy==1.26.4",
        "fastapi==0.115.6",
        "pydantic==2.10.4",
        "python-dotenv==1.0.1",
        "httpx==0.28.1",
    )
    # Bake the embedding model into the image so cold starts do not wait on a
    # HuggingFace download.
    .run_commands(
        "python -c \"from sentence_transformers import SentenceTransformer; "
        "SentenceTransformer('BAAI/bge-small-en-v1.5')\""
    )
    .env({"PYTHONPATH": "/root/src", "HF_HUB_OFFLINE": "1"})
    .add_local_dir("src", remote_path="/root/src")
    # Ship the eval set so the retrieval-tier metrics can be computed live.
    .add_local_dir("eval", remote_path="/root/eval")
)

app = modal.App(APP_NAME)
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

# Cached across warm invocations in the same container.
_INDEX: Any = None
_EVAL: Any = None


def _index_root() -> str:
    """Locate the index on the volume.

    ``modal volume put <vol> ./data/index /`` uploads *into* a directory named
    after the source, so the files land at ``/index/index`` rather than the
    mount root. Accepting either layout avoids a confusing "no index" error
    after an otherwise correct deploy.
    """
    import os

    for candidate in (INDEX_MOUNT, os.path.join(INDEX_MOUNT, "index")):
        if os.path.isfile(os.path.join(candidate, "index_meta.json")):
            return candidate
    return INDEX_MOUNT


def _get_index():
    global _INDEX
    if _INDEX is None:
        from fderag.index import HybridIndex

        root = _index_root()
        _INDEX = HybridIndex.load(root)
        print(f"[modal] loaded index from {root} with {len(_INDEX.chunks)} chunks")
    return _INDEX


def _check_auth(authorization: Optional[str]) -> None:
    from fastapi import HTTPException

    expected = os.environ.get("RETRIEVAL_TOKEN")
    if not expected:
        return  # No token configured: open endpoint (fine for a demo).
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if supplied != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")


@app.function(
    image=image,
    volumes={INDEX_MOUNT: volume},
    secrets=[modal.Secret.from_name("fde-rag-auth", required_keys=[])],
    timeout=300,
    memory=4096,
    # Keep one container warm. Loading the 46k-chunk index and building BM25
    # takes ~20-30s on a cold start, and scaling to zero made every first query
    # after an idle period pay that. One warm replica removes the spike.
    min_containers=1,
    scaledown_window=600,
)
@modal.asgi_app()
def web():
    from fastapi import FastAPI, Header, HTTPException

    api = FastAPI(title="fde-rag retrieval arm", version="0.1.0")

    @api.get("/health")
    def health() -> dict[str, Any]:
        try:
            idx = _get_index()
        except FileNotFoundError as exc:
            return {"status": "no-index", "detail": str(exc)}

        # Report whether dense retrieval is actually available, not just whether
        # vectors are present. The image runs with HF_HUB_OFFLINE=1, so if the
        # embedding model was not baked in at build time the encoder cannot load
        # and hybrid search would fail at query time rather than here.
        has_vectors = idx.embeddings is not None
        encoder_ok, encoder_err = None, None
        if has_vectors:
            try:
                idx._encoder()
                encoder_ok = True
            except Exception as exc:  # noqa: BLE001 - surfaced to the caller
                encoder_ok = False
                encoder_err = f"{type(exc).__name__}: {exc}"[:300]

        return {
            "status": "ok",
            "n_chunks": len(idx.chunks),
            "mode": "hybrid" if (has_vectors and encoder_ok) else "bm25-only",
            "has_vectors": has_vectors,
            "encoder_loadable": encoder_ok,
            "encoder_error": encoder_err,
        }

    @api.get("/facts")
    def facts(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
        _check_auth(authorization)
        return _get_index().corpus_facts()

    @api.get("/ontology")
    def ontology(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
        _check_auth(authorization)
        return _get_index().ontology()

    @api.get("/documents")
    def documents(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
        _check_auth(authorization)
        return {"documents": _get_index().documents()}

    @api.get("/eval")
    def evaluation(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
        _check_auth(authorization)
        global _EVAL
        if _EVAL is None:
            from fderag.evaluation import run_retrieval_eval

            _EVAL = run_retrieval_eval(_get_index())
        return _EVAL

    @api.post("/search")
    def search(
        req: SearchRequest, authorization: Optional[str] = Header(default=None)
    ) -> dict[str, Any]:
        _check_auth(authorization)
        from fderag.pipeline import run_retrieval

        try:
            result = run_retrieval(_get_index(), req.question, total_chunks=req.total_chunks)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return result.to_dict()

    return api
