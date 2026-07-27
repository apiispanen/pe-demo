"""Run the web app: ``python -m fderag.webapp``."""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    print(f"[webapp] starting on http://{host}:{port}")
    print("[webapp] log in at /login")
    uvicorn.run("fderag.webapp.server:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
