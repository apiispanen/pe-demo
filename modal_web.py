"""Deploy the full eliza web app (login + UI + answer call) on Modal.

This is separate from ``modal_app.py`` (the retrieval arm). The two-service split
mirrors the local setup: this container serves the FastAPI UI and makes the
single LLM call, and it calls the *deployed* retrieval arm over HTTP for search /
ontology / facts. That keeps this image light — no torch, no index — since
retrieval lives behind its own service.

Setup:
    modal secret create eliza-web \
        ANTHROPIC_API_KEY=sk-ant-... \
        SESSION_SECRET=<random> \
        AUTH_USERNAME=analyst AUTH_PASSWORD=pe-demo-2026 \
        RETRIEVAL_TOKEN=<same token as the retrieval arm>
    modal deploy modal_web.py
"""

from __future__ import annotations

import modal

RETRIEVAL_URL = "https://drew-1--fde-rag-retrieval-web.modal.run"

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "fastapi==0.115.6",
        "uvicorn==0.34.0",
        "anthropic==0.42.0",
        "jinja2==3.1.5",
        "itsdangerous==2.2.0",
        "python-multipart==0.0.20",
        "markdown==3.7",
        "httpx==0.28.1",
        "pydantic==2.10.4",
        "python-dotenv==1.0.1",
        "rank-bm25==0.2.2",   # imported by the retrieval-client module at load
        "numpy==1.26.4",
    )
    .env(
        {
            "PYTHONPATH": "/root/src",
            "LLM_PROVIDER": "anthropic",
            "ANTHROPIC_MODEL": "claude-sonnet-5",
            "RETRIEVAL_URL": RETRIEVAL_URL,   # web app calls the retrieval arm remotely
        }
    )
    .add_local_dir("src", remote_path="/root/src")
)

app = modal.App("eliza-web")


@app.function(
    image=image,
    secrets=[modal.Secret.from_name("eliza-web")],
    timeout=300,
    memory=2048,
    min_containers=1,   # keep one warm so /login and the first answer are snappy
)
@modal.asgi_app(label="eliza-pe-firm")
def web():
    from fderag.webapp.server import app as fastapi_app

    return fastapi_app
