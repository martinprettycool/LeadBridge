import uvicorn
from fastapi import FastAPI

app = FastAPI(title="LeadBridge")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def main() -> None:
    uvicorn.run(app)
