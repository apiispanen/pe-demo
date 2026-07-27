"""Launch the FastAPI web app.

    python run_api.py                 # http://127.0.0.1:8000
    HOST=0.0.0.0 PORT=8080 python run_api.py

Then open /login. Demo credentials are shown on the login page (and in the
README) unless you override AUTH_USERNAME / AUTH_PASSWORD.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

import uvicorn  # noqa: E402


def main() -> int:
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    print(f"Filing Intelligence — http://{host}:{port}/login")
    uvicorn.run("fderag.webapp.server:app", host=host, port=port, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
