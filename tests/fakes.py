import json
from dataclasses import dataclass

import httpx

from newsbot.models import AnalyzedArticle, RawArticle


class FakeAsyncResponse:
    def __init__(self, url: str, text: str = "", status_code: int = 200):
        self.url = url
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("GET", self.url)
            response = httpx.Response(self.status_code, request=request, text=self.text)
            raise httpx.HTTPStatusError(
                f"{self.status_code} error for {self.url}",
                request=request,
                response=response,
            )


class FakeAsyncClient:
    def __init__(self, responses: dict[str, FakeAsyncResponse | Exception]):
        self.responses = responses
        self.requests: list[dict[str, object]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url: str, **kwargs):
        self.requests.append({"url": url, "kwargs": kwargs})
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return response


class RecordingArticleDB:
    def __init__(self, duplicate_guids: set[str] | None = None):
        self.duplicate_guids = duplicate_guids or set()
        self.inserted: list[RawArticle] = []
        self.next_id = 1

    def insert_article(self, article: RawArticle) -> int | None:
        self.inserted.append(article.model_copy(deep=True))
        if article.guid in self.duplicate_guids:
            return None
        article_id = self.next_id
        self.next_id += 1
        return article_id


class RecordingAnalysisDB:
    def __init__(self):
        self.inserted: list[AnalyzedArticle] = []
        self.marked_article_ids: list[int] = []

    def insert_analyzed(self, item: AnalyzedArticle):
        self.inserted.append(item)

    def mark_article_analyzed(self, article_id: int):
        self.marked_article_ids.append(article_id)


@dataclass
class FakeScriptedAudioResult:
    audio: bytes
    elapsed: float
    segments: list[bytes] | None = None

    def __post_init__(self):
        if self.segments is None:
            self.segments = [self.audio]


class FakeResponse:
    def __init__(
        self,
        *,
        url: str = "https://example.com",
        json_data: dict | list | None = None,
        text: str = "",
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
    ):
        self.url = url
        self._json_data = json_data
        self.text = text
        self.status_code = status_code
        self.headers = headers or {}
        self.content = content if content is not None else text.encode("utf-8")

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("GET", self.url)
            response = httpx.Response(
                self.status_code,
                request=request,
                text=self.text,
                headers=self.headers,
                content=self.content,
            )
            raise httpx.HTTPStatusError(
                f"{self.status_code} error for {self.url}",
                request=request,
                response=response,
            )

    def json(self):
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.text)


class FakeWebSocket:
    def __init__(self, frames: list[bytes | str]):
        self.frames = list(frames)
        self.sent: list[bytes] = []
        self.closed = False

    async def recv(self):
        if not self.frames:
            raise AssertionError("No websocket frames left to receive")
        return self.frames.pop(0)

    async def send(self, data: bytes):
        self.sent.append(data)

    async def close(self):
        self.closed = True


class FakeWebSocketConnector:
    def __init__(self, sessions: list[FakeWebSocket]):
        self.sessions = list(sessions)
        self.calls: list[dict[str, object]] = []

    async def __call__(self, url: str, additional_headers: dict[str, str]):
        self.calls.append({"url": url, "headers": additional_headers})
        if not self.sessions:
            raise AssertionError("No websocket sessions left to allocate")
        return self.sessions.pop(0)
