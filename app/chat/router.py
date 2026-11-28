import asyncio

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.sessions import user_for_access_token
from app.chat import service
from app.chat.schemas import ChatRequest, ChatResponse, StreamChunk
from app.common.exceptions import AppError
from app.dependencies import get_current_user, get_db
from app.users.models import User
from config.logging import get_logger
from config.settings import get_settings
from db.session import AsyncSessionLocal

router = APIRouter()
logger = get_logger("chat")

AUTH_TIMEOUT_SECONDS = 10
WS_UNAUTHORIZED = 4401  # custom close code: "unauthorized"
WS_FORBIDDEN_ORIGIN = 4403


@router.post("/{conversation_id}/message", response_model=ChatResponse)
async def send_chat_message(
    conversation_id: str,
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.run_turn(db, user.id, conversation_id, payload)


def _origin_allowed(websocket: WebSocket) -> bool:
    """Browsers always send Origin on WebSockets; CORS does not cover them, so check it here.
    Native apps send no Origin and are allowed (they still need a token)."""
    origin = websocket.headers.get("origin")
    if origin is None:
        return True
    allowed = get_settings().cors_origins_list
    return "*" in allowed or origin in allowed


async def _authenticate(websocket: WebSocket) -> User | None:
    """
    The access token comes in the first message: {"type": "auth", "token": "<access token>"}.
    (A ?token= query parameter still works for older clients, but URLs end up in
    proxy logs, so new clients should not use it.)
    """
    token = websocket.query_params.get("token")
    if not token:
        try:
            first = await asyncio.wait_for(websocket.receive_json(), timeout=AUTH_TIMEOUT_SECONDS)
        except (asyncio.TimeoutError, ValueError, WebSocketDisconnect):
            return None
        if not isinstance(first, dict) or first.get("type") != "auth" or not isinstance(first.get("token"), str):
            return None
        token = first["token"]
    async with AsyncSessionLocal() as db:
        try:
            return await user_for_access_token(db, token)
        except AppError:
            return None


async def _still_allowed(user: User) -> bool:
    """Re-check on every message: a deactivated or logged-out user is cut off mid-socket."""
    async with AsyncSessionLocal() as db:
        current = await db.get(User, user.id)
        return current is not None and current.is_active and current.token_version == user.token_version


@router.websocket("/{conversation_id}/stream")
async def stream_chat_message(websocket: WebSocket, conversation_id: str):
    if not _origin_allowed(websocket):
        await websocket.close(code=WS_FORBIDDEN_ORIGIN)
        return
    await websocket.accept()

    user = await _authenticate(websocket)
    if user is None:
        await websocket.close(code=WS_UNAUTHORIZED)
        return
    await websocket.send_json({"type": "ready"})

    try:
        while True:
            data = await websocket.receive_json()
            if not await _still_allowed(user):
                await websocket.close(code=WS_UNAUTHORIZED)
                return
            try:
                payload = ChatRequest.model_validate(data if isinstance(data, dict) else {})
            except ValidationError:
                await websocket.send_json({"error": "Send {\"question\": \"...\"} with a question of 1-4000 characters."})
                continue

            async with AsyncSessionLocal() as db:
                try:
                    message = await service.run_turn(db, user.id, conversation_id, payload)
                except AppError as e:  # e.g. 402 allowance used up, 404, 429
                    await websocket.send_json({"error": e.detail, "status": e.status_code})
                    continue
                except Exception:
                    logger.exception("chat_stream_failed", conversation_id=conversation_id)
                    await websocket.send_json({"error": "Something went wrong. Please try again.", "status": 500})
                    continue

            # Simulate streaming by sending the response in small chunks.
            words = message.content.split(" ")
            for i, word in enumerate(words):
                chunk = StreamChunk(delta=word + " ", done=(i == len(words) - 1))
                await websocket.send_json(chunk.model_dump())
                await asyncio.sleep(0.02)

    except WebSocketDisconnect:
        pass
