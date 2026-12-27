from fastapi import FastAPI

app = FastAPI(title="Twiggy Genie", version="0.1.0")


@app.get("/health")
def health() -> dict[str, bool]:
    """Liveness check for Render and uptime monitors."""
    return {"ok": True}
