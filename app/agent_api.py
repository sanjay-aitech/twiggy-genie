from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials

from app.genie import genie_agent, new_chat_id
from app.api import bearer_scheme, get_current_user
from app.models import User
from app.schemas import ChatRequest

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("/stream")
def stream_chat(
    payload: ChatRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
) -> StreamingResponse:
    chat_id = payload.chat_id or new_chat_id()
    if credentials is None:
        raise RuntimeError("Authenticated chat credentials are missing.")
    return StreamingResponse(
        genie_agent.stream(
            current_user.id,
            chat_id,
            payload.message,
            credentials.credentials,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
