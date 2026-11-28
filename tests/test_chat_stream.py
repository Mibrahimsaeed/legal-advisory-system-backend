"""The chat WebSocket: first-message auth, Origin check, answers and errors.

Starlette's TestClient runs the app on its own event loop in a thread, so the
database pool is released before and after (its connections belong to the
test loop)."""

import asyncio

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app
from db.session import engine
from tests.helpers import bearer

pytestmark = [
    # Connections opened on TestClient's loop can't be closed from the test loop.
    pytest.mark.filterwarnings("ignore::ResourceWarning"),
]

PASSWORD = "streampass123"


async def _setup(client, email):
    await client.post("/auth/register", json={"email": email, "password": PASSWORD})
    tokens = (await client.post("/auth/login", json={"email": email, "password": PASSWORD})).json()
    conv = (await client.post("/conversations", headers=bearer(tokens["access_token"]), json={})).json()["id"]
    return tokens["access_token"], conv


async def _in_thread(fn):
    await engine.dispose()
    try:
        return await asyncio.to_thread(fn)
    finally:
        await engine.dispose(close=False)


def _collect_answer(ws) -> str:
    text = ""
    while True:
        frame = ws.receive_json()
        assert "error" not in frame, frame
        text += frame["delta"]
        if frame["done"]:
            return text


async def test_stream_answers_after_first_message_auth(client):
    token, conv = await _setup(client, "streamer@example.com")

    def talk():
        with TestClient(app) as tc, tc.websocket_connect(f"/chat/{conv}/stream") as ws:
            ws.send_json({"type": "auth", "token": token})
            assert ws.receive_json() == {"type": "ready"}
            ws.send_json({"question": "What is bail?"})
            answer = _collect_answer(ws)
            ws.send_json({"question": ""})
            invalid = ws.receive_json()
            return answer, invalid

    answer, invalid = await _in_thread(talk)
    assert "What is bail?" in answer
    assert "error" in invalid
    history = (await client.get(f"/conversations/{conv}/messages", headers=bearer(token))).json()
    assert [m["role"] for m in history["items"]] == ["user", "assistant"]


async def test_stream_rejects_bad_token_foreign_origin_and_other_users_chat(client):
    token, conv = await _setup(client, "streamer2@example.com")
    other_token, _ = await _setup(client, "streamer3@example.com")

    def attempts():
        out = {}
        with TestClient(app) as tc:
            with tc.websocket_connect(f"/chat/{conv}/stream") as ws:
                ws.send_json({"type": "auth", "token": "garbage"})
                with pytest.raises(WebSocketDisconnect) as closed:
                    ws.receive_json()
                out["bad_token"] = closed.value.code
            with pytest.raises(WebSocketDisconnect) as refused:
                with tc.websocket_connect(f"/chat/{conv}/stream", headers={"origin": "https://evil.example"}) as ws:
                    ws.receive_json()
            out["origin"] = refused.value.code
            with tc.websocket_connect(f"/chat/{conv}/stream?token={other_token}") as ws:
                assert ws.receive_json() == {"type": "ready"}
                ws.send_json({"question": "let me in"})
                out["foreign_chat"] = ws.receive_json()
        return out

    out = await _in_thread(attempts)
    assert out["bad_token"] == 4401
    assert out["origin"] == 4403
    assert out["foreign_chat"]["status"] == 404


async def test_stream_cuts_off_a_logged_out_user(client):
    token, conv = await _setup(client, "streamer4@example.com")

    def talk_after_logout():
        with TestClient(app) as tc, tc.websocket_connect(f"/chat/{conv}/stream") as ws:
            ws.send_json({"type": "auth", "token": token})
            assert ws.receive_json() == {"type": "ready"}
            assert tc.post("/auth/logout-all", headers=bearer(token)).status_code == 204
            ws.send_json({"question": "still there?"})
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            return closed.value.code

    assert await _in_thread(talk_after_logout) == 4401
