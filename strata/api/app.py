"""FastAPI application wiring for Strata."""

from fastapi import FastAPI

app = FastAPI(
    title="Strata API",
    version="0.1.0",
    summary="API surface for Strata graph and findings data.",
)


@app.get("/health", tags=["system"])
def healthcheck() -> dict[str, str]:
    """Return a minimal health response for local development."""

    return {"status": "ok"}
