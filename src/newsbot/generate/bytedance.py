"""ByteDance Podcast TTS client for daily news audio via Volcengine WebSocket API.

Protocol: binary wire format from Volcengine SAMI SDK.
API: supports both action=0 (vendor-generated dialogue) and
action=3 (pre-written dialogue passed in by this app).
"""

import asyncio
import io
import json
import logging
import struct
import time
import uuid
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Callable

import websockets

from newsbot.config import settings
from newsbot.generate.daily_hosts import VOICE_DAYI, VOICE_MIZAI
from newsbot.hosts import VOICE_DAWEI, VOICE_ZHIYUAN

logger = logging.getLogger(__name__)

# ── Volcengine constants
WS_URL = "wss://openspeech.bytedance.com/api/v3/sami/podcasttts"
RESOURCE_ID = "volc.service_type.10050"
APP_KEY = "aGjiRDfUWi"


def _host_map() -> dict[str, str]:
    mapping = {
        VOICE_MIZAI: "苏苏",
        VOICE_DAYI: "大一",
    }
    mapping[VOICE_DAWEI] = "大伟"
    mapping[VOICE_ZHIYUAN] = "志远"
    return mapping


# ── Wire protocol enums


class MsgType(IntEnum):
    Invalid = 0
    FullClientRequest = 0b1
    AudioOnlyClient = 0b10
    FullServerResponse = 0b1001
    AudioOnlyServer = 0b1011
    FrontEndResultServer = 0b1100
    Error = 0b1111


class MsgTypeFlagBits(IntEnum):
    NoSeq = 0
    PositiveSeq = 0b1
    LastNoSeq = 0b10
    NegativeSeq = 0b11
    WithEvent = 0b100


class VersionBits(IntEnum):
    Version1 = 1


class HeaderSizeBits(IntEnum):
    HeaderSize4 = 1


class SerializationBits(IntEnum):
    Raw = 0
    JSON = 0b1


class CompressionBits(IntEnum):
    None_ = 0


class EventType(IntEnum):
    None_ = 0
    StartConnection = 1
    FinishConnection = 2
    ConnectionStarted = 50
    ConnectionFailed = 51
    ConnectionFinished = 52
    StartSession = 100
    FinishSession = 102
    SessionStarted = 150
    SessionFinished = 152
    UsageResponse = 154
    PodcastRoundStart = 360
    PodcastRoundResponse = 361
    PodcastRoundEnd = 362
    PodcastEnd = 363


# ── Wire protocol message


@dataclass
class Message:
    """Binary wire-format message for Volcengine SAMI WebSocket API."""

    version: VersionBits = VersionBits.Version1
    header_size: HeaderSizeBits = HeaderSizeBits.HeaderSize4
    type: MsgType = MsgType.Invalid
    flag: MsgTypeFlagBits = MsgTypeFlagBits.NoSeq
    serialization: SerializationBits = SerializationBits.JSON
    compression: CompressionBits = CompressionBits.None_

    event: EventType = EventType.None_
    session_id: str = ""
    connect_id: str = ""
    sequence: int = 0
    error_code: int = 0
    payload: bytes = b""

    @classmethod
    def from_bytes(cls, data: bytes) -> "Message":
        if len(data) < 3:
            raise ValueError(f"Data too short: {len(data)} bytes")
        type_and_flag = data[1]
        msg = cls(
            type=MsgType(type_and_flag >> 4),
            flag=MsgTypeFlagBits(type_and_flag & 0b1111),
        )
        msg._unmarshal(data)
        return msg

    def marshal(self) -> bytes:
        buf = io.BytesIO()
        header = [
            (self.version << 4) | self.header_size,
            (self.type << 4) | self.flag,
            (self.serialization << 4) | self.compression,
        ]
        header_bytes = 4 * self.header_size
        header.extend([0] * (header_bytes - len(header)))
        buf.write(bytes(header))
        for w in self._writers():
            w(buf)
        return buf.getvalue()

    # ── Internal serialization

    def _unmarshal(self, data: bytes) -> None:
        buf = io.BytesIO(data)
        b0 = buf.read(1)[0]
        self.version = VersionBits(b0 >> 4)
        self.header_size = HeaderSizeBits(b0 & 0b1111)
        buf.read(1)  # skip type/flag (already parsed)
        b2 = buf.read(1)[0]
        self.serialization = SerializationBits(b2 >> 4)
        self.compression = CompressionBits(b2 & 0b1111)
        buf.read(4 * self.header_size - 3)  # skip header padding
        for r in self._readers():
            r(buf)

    def _writers(self) -> list[Callable[[io.BytesIO], None]]:
        ws: list[Callable[[io.BytesIO], None]] = []
        if self.flag == MsgTypeFlagBits.WithEvent:
            ws.extend([self._write_event, self._write_session_id])
        if self.type == MsgType.Error:
            ws.append(self._write_error_code)
        elif self.flag in (MsgTypeFlagBits.PositiveSeq, MsgTypeFlagBits.NegativeSeq):
            ws.append(self._write_sequence)
        ws.append(self._write_payload)
        return ws

    def _readers(self) -> list[Callable[[io.BytesIO], None]]:
        rs: list[Callable[[io.BytesIO], None]] = []
        if self.type == MsgType.Error:
            rs.append(self._read_error_code)
        elif self.flag in (MsgTypeFlagBits.PositiveSeq, MsgTypeFlagBits.NegativeSeq):
            rs.append(self._read_sequence)
        if self.flag == MsgTypeFlagBits.WithEvent:
            rs.extend([self._read_event, self._read_session_id, self._read_connect_id])
        rs.append(self._read_payload)
        return rs

    def _write_event(self, buf: io.BytesIO) -> None:
        buf.write(struct.pack(">i", self.event))

    def _write_session_id(self, buf: io.BytesIO) -> None:
        if self.event in (
            EventType.StartConnection,
            EventType.FinishConnection,
            EventType.ConnectionStarted,
            EventType.ConnectionFailed,
        ):
            return
        sid = self.session_id.encode()
        buf.write(struct.pack(">I", len(sid)))
        buf.write(sid)

    def _write_sequence(self, buf: io.BytesIO) -> None:
        buf.write(struct.pack(">i", self.sequence))

    def _write_error_code(self, buf: io.BytesIO) -> None:
        buf.write(struct.pack(">I", self.error_code))

    def _write_payload(self, buf: io.BytesIO) -> None:
        buf.write(struct.pack(">I", len(self.payload)))
        buf.write(self.payload)

    def _read_event(self, buf: io.BytesIO) -> None:
        d = buf.read(4)
        if d:
            self.event = EventType(struct.unpack(">i", d)[0])

    def _read_session_id(self, buf: io.BytesIO) -> None:
        if self.event in (
            EventType.StartConnection,
            EventType.FinishConnection,
            EventType.ConnectionStarted,
            EventType.ConnectionFailed,
            EventType.ConnectionFinished,
        ):
            return
        d = buf.read(4)
        if d:
            n = struct.unpack(">I", d)[0]
            if n:
                self.session_id = buf.read(n).decode()

    def _read_connect_id(self, buf: io.BytesIO) -> None:
        if self.event in (
            EventType.ConnectionStarted,
            EventType.ConnectionFailed,
            EventType.ConnectionFinished,
        ):
            d = buf.read(4)
            if d:
                n = struct.unpack(">I", d)[0]
                if n:
                    self.connect_id = buf.read(n).decode()

    def _read_sequence(self, buf: io.BytesIO) -> None:
        d = buf.read(4)
        if d:
            self.sequence = struct.unpack(">i", d)[0]

    def _read_error_code(self, buf: io.BytesIO) -> None:
        d = buf.read(4)
        if d:
            self.error_code = struct.unpack(">I", d)[0]

    def _read_payload(self, buf: io.BytesIO) -> None:
        d = buf.read(4)
        if d:
            n = struct.unpack(">I", d)[0]
            if n:
                self.payload = buf.read(n)


# ── Protocol helpers


async def _recv(ws: Any) -> Message:
    data = await ws.recv()
    if isinstance(data, str):
        raise ValueError(f"Unexpected text frame: {data}")
    return Message.from_bytes(data)


async def _wait(
    ws: Any,
    msg_type: MsgType,
    event_type: EventType,
) -> Message:
    while True:
        msg = await _recv(ws)
        if msg.type == msg_type and msg.event == event_type:
            return msg
        # Allow non-matching messages (e.g. intermediate audio chunks)
        if msg.type == MsgType.Error:
            err = msg.payload.decode("utf-8", "ignore")
            raise RuntimeError(f"Server error (code={msg.error_code}): {err}")


async def _send_event(
    ws: Any,
    event: EventType,
    payload: bytes = b"{}",
    session_id: str = "",
) -> None:
    msg = Message(
        type=MsgType.FullClientRequest,
        flag=MsgTypeFlagBits.WithEvent,
        event=event,
        session_id=session_id,
        payload=payload,
    )
    await ws.send(msg.marshal())


# ── Public API


@dataclass
class PodcastResult:
    """Result from ByteDance podcast TTS."""

    audio: bytes  # raw MP3 bytes
    script: list[dict]  # [{"speaker": "...", "text": "..."}, ...]
    segments: list[bytes]  # per-round MP3 chunks (speech only, no music)
    elapsed: float  # seconds


async def generate_news_audio(
    highlights_text: str,
    *,
    use_head_music: bool = True,
    use_tail_music: bool = True,
) -> PodcastResult:
    """Generate dual-host news audio via ByteDance podcast TTS (action=0).

    Feeds structured highlights text to ByteDance's built-in LLM, which
    generates a two-host dialogue and renders dual-voice audio.

    Requires NEWSBOT_VOLCENGINE_APP_ID and NEWSBOT_VOLCENGINE_ACCESS_TOKEN.
    """
    app_id = settings.volcengine_app_id
    access_token = settings.volcengine_access_token
    if not app_id or not access_token:
        raise RuntimeError(
            "ByteDance TTS requires NEWSBOT_VOLCENGINE_APP_ID and NEWSBOT_VOLCENGINE_ACCESS_TOKEN"
        )

    req_params = {
        "input_id": "newsbot_daily",
        "action": 0,
        "input_text": highlights_text,
        "use_head_music": use_head_music,
        "use_tail_music": use_tail_music,
        "input_info": {
            "input_url": "",
            "return_audio_url": False,
            "only_nlp_text": False,
        },
        "speaker_info": {
            "random_order": False,
            "speakers": [VOICE_DAYI, VOICE_MIZAI],
        },
        "audio_config": {
            "format": "mp3",
            "sample_rate": 24000,
            "speech_rate": 0,
        },
        "aigc_watermark": False,
    }
    return await _generate_audio(req_params, app_id=app_id, access_token=access_token)


async def generate_scripted_news_audio(
    nlp_texts: list[dict],
    *,
    speakers: list[str] | tuple[str, str],
    use_head_music: bool = True,
    use_tail_music: bool = True,
    text_only: bool = False,
) -> PodcastResult:
    """Generate dual-host news audio from an app-authored script via action=3."""
    app_id = settings.volcengine_app_id
    access_token = settings.volcengine_access_token
    if not app_id or not access_token:
        raise RuntimeError(
            "ByteDance TTS requires NEWSBOT_VOLCENGINE_APP_ID and NEWSBOT_VOLCENGINE_ACCESS_TOKEN"
        )

    req_params = {
        "input_id": "newsbot_daily_scripted",
        "action": 3,
        "nlp_texts": nlp_texts,
        "use_head_music": use_head_music,
        "use_tail_music": use_tail_music,
        "input_info": {
            "input_url": "",
            "return_audio_url": False,
            "only_nlp_text": text_only,
        },
        "speaker_info": {
            "random_order": False,
            "speakers": list(speakers),
        },
        "audio_config": {
            "format": "mp3",
            "sample_rate": 24000,
            "speech_rate": 0,
        },
        "aigc_watermark": False,
    }
    return await _generate_audio(req_params, app_id=app_id, access_token=access_token)


async def _generate_audio(
    req_params: dict,
    *,
    app_id: str,
    access_token: str,
) -> PodcastResult:
    headers = {
        "X-Api-App-Id": app_id,
        "X-Api-App-Key": APP_KEY,
        "X-Api-Access-Key": access_token,
        "X-Api-Resource-Id": RESOURCE_ID,
        "X-Api-Connect-Id": str(uuid.uuid4()),
    }

    # ── WebSocket session with retry
    is_round_end = True
    last_round_id = -1
    task_id = ""
    podcast_audio = bytearray()
    podcast_texts: list[dict] = []
    podcast_segments: list[bytes] = []
    start_time = time.time()
    max_retries = 5

    for attempt in range(max_retries):
        ws = await websockets.connect(WS_URL, additional_headers=headers)
        try:
            if not is_round_end:
                req_params["retry_info"] = {
                    "retry_task_id": task_id,
                    "last_finished_round_id": last_round_id,
                }

            await _send_event(ws, EventType.StartConnection)
            await _wait(ws, MsgType.FullServerResponse, EventType.ConnectionStarted)

            session_id = str(uuid.uuid4())
            if not task_id:
                task_id = session_id
            await _send_event(
                ws,
                EventType.StartSession,
                json.dumps(req_params).encode(),
                session_id,
            )
            await _wait(ws, MsgType.FullServerResponse, EventType.SessionStarted)

            await _send_event(ws, EventType.FinishSession, session_id=session_id)

            audio_chunk = bytearray()
            current_round = 0

            while True:
                msg = await _recv(ws)

                if (
                    msg.type == MsgType.AudioOnlyServer
                    and msg.event == EventType.PodcastRoundResponse
                ):
                    audio_chunk.extend(msg.payload)

                elif msg.type == MsgType.Error:
                    err = msg.payload.decode("utf-8", "ignore")
                    raise RuntimeError(f"Server error (code={msg.error_code}): {err}")

                elif msg.type == MsgType.FullServerResponse:
                    if msg.event == EventType.PodcastRoundStart:
                        data = json.loads(msg.payload.decode())
                        current_round = data.get("round_id", 0)
                        is_round_end = False
                        if data.get("text"):
                            podcast_texts.append(
                                {
                                    "text": data["text"],
                                    "speaker": data.get("speaker", ""),
                                }
                            )
                        host = _host_map().get(data.get("speaker", ""), str(current_round))
                        preview = data.get("text", "")[:60]
                        logger.info("Round %d [%s]: %s...", current_round, host, preview)

                    elif msg.event == EventType.PodcastRoundEnd:
                        data = json.loads(msg.payload.decode())
                        if data.get("is_error"):
                            logger.warning("Round %d errored, retrying", current_round)
                            break
                        is_round_end = True
                        last_round_id = current_round
                        if audio_chunk:
                            podcast_audio.extend(audio_chunk)
                            podcast_segments.append(bytes(audio_chunk))
                            audio_chunk.clear()

                    elif msg.event == EventType.UsageResponse:
                        data = json.loads(msg.payload.decode())
                        logger.info("Usage: %s", json.dumps(data, ensure_ascii=False))

                if msg.event == EventType.SessionFinished:
                    break

            await _send_event(ws, EventType.FinishConnection)
            await _wait(ws, MsgType.FullServerResponse, EventType.ConnectionFinished)

            if is_round_end:
                elapsed = time.time() - start_time
                logger.info(
                    "ByteDance TTS done: %d turns, %d KB, %.1fs",
                    len(podcast_texts),
                    len(podcast_audio) // 1024,
                    elapsed,
                )
                return PodcastResult(
                    audio=bytes(podcast_audio),
                    script=podcast_texts,
                    segments=podcast_segments,
                    elapsed=elapsed,
                )

            # Round didn't finish — retry
            logger.warning("Incomplete round, retry %d/%d", attempt + 1, max_retries)
            await asyncio.sleep(1)

        finally:
            await ws.close()

    raise RuntimeError(f"ByteDance TTS failed after {max_retries} retries")
