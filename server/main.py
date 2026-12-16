from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.config import get_settings
from routers import auth, pr

settings = get_settings()

app = FastAPI(title="PR Review Assistant API", version="0.1.0")

# The browser sends the session cookie cross-origin (client :3000 -> api :8000),
# so credentials must be allowed and the origin explicitly listed (no wildcard).
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(pr.router)


@app.get("/healthz", tags=["meta"])
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
