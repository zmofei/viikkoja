import json

import pytest

from newsbot.generate import bytedance as bytedance_module
from tests.fakes import FakeWebSocket, FakeWebSocketConnector


def _marshal_message(**overrides) -> bytes:
    msg = bytedance_module.Message(**overrides)
    return msg.marshal()


def test_message_roundtrip_preserves_event_session_and_payload():
    raw = _marshal_message(
        type=bytedance_module.MsgType.FullClientRequest,
        flag=bytedance_module.MsgTypeFlagBits.WithEvent,
        event=bytedance_module.EventType.StartSession,
        session_id="session-1",
        payload=b'{"hello":"world"}',
    )

    parsed = bytedance_module.Message.from_bytes(raw)

    assert parsed.type == bytedance_module.MsgType.FullClientRequest
    assert parsed.flag == bytedance_module.MsgTypeFlagBits.WithEvent
    assert parsed.event == bytedance_module.EventType.StartSession
    assert parsed.session_id == "session-1"
    assert parsed.payload == b'{"hello":"world"}'


@pytest.mark.anyio
async def test_wait_skips_nonmatching_messages_until_target_arrives():
    ws = FakeWebSocket(
        [
            _marshal_message(
                type=bytedance_module.MsgType.AudioOnlyServer,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundResponse,
                session_id="session-1",
                payload=b"audio-chunk",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.SessionStarted,
                session_id="session-1",
                payload=b"{}",
            ),
        ]
    )

    msg = await bytedance_module._wait(
        ws,
        bytedance_module.MsgType.FullServerResponse,
        bytedance_module.EventType.SessionStarted,
    )

    assert msg.event == bytedance_module.EventType.SessionStarted
    assert msg.session_id == "session-1"


@pytest.mark.anyio
async def test_wait_raises_on_server_error_frame():
    ws = FakeWebSocket(
        [
            _marshal_message(
                type=bytedance_module.MsgType.Error,
                error_code=48001,
                payload=b"bad request",
            )
        ]
    )

    with pytest.raises(RuntimeError, match="Server error"):
        await bytedance_module._wait(
            ws,
            bytedance_module.MsgType.FullServerResponse,
            bytedance_module.EventType.SessionStarted,
        )


@pytest.mark.anyio
async def test_generate_scripted_news_audio_builds_action_three_request(monkeypatch):
    captured: dict[str, object] = {}

    async def fake_generate_audio(req_params, *, app_id, access_token):
        captured["req_params"] = req_params
        captured["app_id"] = app_id
        captured["access_token"] = access_token
        return bytedance_module.PodcastResult(audio=b"audio", script=[], segments=[], elapsed=1.0)

    monkeypatch.setattr(bytedance_module.settings, "volcengine_app_id", "app-1")
    monkeypatch.setattr(bytedance_module.settings, "volcengine_access_token", "token-1")
    monkeypatch.setattr(bytedance_module, "_generate_audio", fake_generate_audio)

    result = await bytedance_module.generate_scripted_news_audio(
        [{"speaker": "voice-1", "text": "hello"}],
        speakers=["voice-1", "voice-2"],
        use_head_music=False,
        use_tail_music=True,
        text_only=True,
    )

    assert result.audio == b"audio"
    assert captured["app_id"] == "app-1"
    assert captured["access_token"] == "token-1"
    assert captured["req_params"]["action"] == 3
    assert captured["req_params"]["nlp_texts"] == [{"speaker": "voice-1", "text": "hello"}]
    assert captured["req_params"]["speaker_info"]["speakers"] == ["voice-1", "voice-2"]
    assert captured["req_params"]["input_info"]["only_nlp_text"] is True
    assert captured["req_params"]["use_head_music"] is False
    assert captured["req_params"]["use_tail_music"] is True


@pytest.mark.anyio
async def test_generate_audio_collects_audio_and_script_from_websocket_flow(monkeypatch):
    session_id = "session-1"
    ws = FakeWebSocket(
        [
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.ConnectionStarted,
                payload=b"{}",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.SessionStarted,
                session_id=session_id,
                payload=b"{}",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundStart,
                session_id=session_id,
                payload=json.dumps(
                    {
                        "round_id": 1,
                        "speaker": bytedance_module.VOICE_DAYI,
                        "text": "第一条新闻来了",
                    }
                ).encode(),
            ),
            _marshal_message(
                type=bytedance_module.MsgType.AudioOnlyServer,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundResponse,
                session_id=session_id,
                payload=b"abc",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundEnd,
                session_id=session_id,
                payload=json.dumps({"is_error": False}).encode(),
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.SessionFinished,
                session_id=session_id,
                payload=b"{}",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.ConnectionFinished,
                payload=b"{}",
            ),
        ]
    )
    connector = FakeWebSocketConnector([ws])
    times = iter([100.0, 104.25])

    monkeypatch.setattr(bytedance_module.websockets, "connect", connector)
    monkeypatch.setattr(bytedance_module.time, "time", lambda: next(times))

    result = await bytedance_module._generate_audio(
        {"action": 3, "nlp_texts": [{"speaker": "voice-1", "text": "hello"}]},
        app_id="app-1",
        access_token="token-1",
    )

    assert result.audio == b"abc"
    assert result.script == [{"text": "第一条新闻来了", "speaker": bytedance_module.VOICE_DAYI}]
    assert result.elapsed == 4.25
    assert ws.closed is True
    assert len(ws.sent) == 4
    assert (
        bytedance_module.Message.from_bytes(ws.sent[0]).event
        == bytedance_module.EventType.StartConnection
    )
    assert (
        bytedance_module.Message.from_bytes(ws.sent[1]).event
        == bytedance_module.EventType.StartSession
    )
    assert (
        bytedance_module.Message.from_bytes(ws.sent[2]).event
        == bytedance_module.EventType.FinishSession
    )
    assert (
        bytedance_module.Message.from_bytes(ws.sent[3]).event
        == bytedance_module.EventType.FinishConnection
    )
    assert connector.calls[0]["headers"]["X-Api-App-Id"] == "app-1"


@pytest.mark.anyio
async def test_generate_audio_retries_after_round_error(monkeypatch):
    first_session_id = "session-1"
    second_session_id = "session-2"
    first_ws = FakeWebSocket(
        [
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.ConnectionStarted,
                payload=b"{}",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.SessionStarted,
                session_id=first_session_id,
                payload=b"{}",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundStart,
                session_id=first_session_id,
                payload=json.dumps(
                    {
                        "round_id": 7,
                        "speaker": bytedance_module.VOICE_MIZAI,
                        "text": "失败轮次",
                    }
                ).encode(),
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundEnd,
                session_id=first_session_id,
                payload=json.dumps({"is_error": True}).encode(),
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.ConnectionFinished,
                payload=b"{}",
            ),
        ]
    )
    second_ws = FakeWebSocket(
        [
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.ConnectionStarted,
                payload=b"{}",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.SessionStarted,
                session_id=second_session_id,
                payload=b"{}",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundStart,
                session_id=second_session_id,
                payload=json.dumps(
                    {
                        "round_id": 8,
                        "speaker": bytedance_module.VOICE_DAYI,
                        "text": "成功轮次",
                    }
                ).encode(),
            ),
            _marshal_message(
                type=bytedance_module.MsgType.AudioOnlyServer,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundResponse,
                session_id=second_session_id,
                payload=b"ok",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.PodcastRoundEnd,
                session_id=second_session_id,
                payload=json.dumps({"is_error": False}).encode(),
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.SessionFinished,
                session_id=second_session_id,
                payload=b"{}",
            ),
            _marshal_message(
                type=bytedance_module.MsgType.FullServerResponse,
                flag=bytedance_module.MsgTypeFlagBits.WithEvent,
                event=bytedance_module.EventType.ConnectionFinished,
                payload=b"{}",
            ),
        ]
    )
    connector = FakeWebSocketConnector([first_ws, second_ws])
    sleep_calls: list[int] = []
    times = [200.0, 203.0]
    uuids = ["connect-1", "task-1", "session-2"]

    async def fake_sleep(seconds):
        sleep_calls.append(seconds)

    def fake_time():
        if len(times) > 1:
            return times.pop(0)
        return times[0]

    def fake_uuid4():
        if len(uuids) > 1:
            return uuids.pop(0)
        return uuids[0]

    monkeypatch.setattr(bytedance_module.websockets, "connect", connector)
    monkeypatch.setattr(bytedance_module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(bytedance_module.time, "time", fake_time)
    monkeypatch.setattr(bytedance_module.uuid, "uuid4", fake_uuid4)

    result = await bytedance_module._generate_audio(
        {"action": 3, "nlp_texts": [{"speaker": "voice-1", "text": "hello"}]},
        app_id="app-1",
        access_token="token-1",
    )

    retry_payload = json.loads(
        bytedance_module.Message.from_bytes(second_ws.sent[1]).payload.decode()
    )
    assert retry_payload["retry_info"] == {
        "retry_task_id": "task-1",
        "last_finished_round_id": -1,
    }
    assert sleep_calls == [1]
    assert result.audio == b"ok"
    assert result.script[-1]["text"] == "成功轮次"
