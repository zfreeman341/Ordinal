from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["connected"]


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    request.app.state.database.check_connection()
    return HealthResponse(status="ok", database="connected")
