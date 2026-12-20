"""The model client against a fake server, and the fake client itself."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from toto.models.client import (
    FakeModelClient,
    Message,
    ModelError,
    ModelOutputError,
    OpenAICompatClient,
)

HELLO: list[Message] = [{"role": "user", "content": "Say hello"}]
SCHEMA = {
    "type": "object",
    "properties": {"n": {"type": "integer"}},
    "required": ["n"],
    "additionalProperties": False,
}


class FakeServer:
    """Answers each path with the next scripted reply and remembers what it was sent."""

    def __init__(self, **replies: Any) -> None:
        self.replies = {"/v1/chat/completions": replies.get("v1"), "/api/chat": replies.get("api")}
        self.requests: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.url.path, json.loads(request.content)))
        reply = self.replies[request.url.path]
        if reply is None:
            return httpx.Response(404, json={"error": {"message": "File Not Found"}})
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    @property
    def paths(self) -> list[str]:
        return [path for path, _ in self.requests]


def v1_reply(text: str | None, finish_reason: str = "stop") -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": text}, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
    }


def api_reply(text: str, done_reason: str = "stop") -> dict[str, Any]:
    return {
        "message": {"content": text},
        "done_reason": done_reason,
        "prompt_eval_count": 12,
        "eval_count": 3,
    }


def client(server: Callable[[httpx.Request], httpx.Response], **options: Any) -> OpenAICompatClient:
    transport = httpx.MockTransport(server)
    return OpenAICompatClient("http://model.test/", "tiny", transport=transport, **options)


async def test_openai_request_and_result() -> None:
    server = FakeServer(v1=v1_reply("hello"))

    result = await client(server).chat(HELLO, max_tokens=50, temperature=0.2)

    assert (result.text, result.tokens_in, result.tokens_out) == ("hello", 12, 3)
    assert result.seconds >= 0
    assert server.requests == [
        (
            "/v1/chat/completions",
            {
                "model": "tiny",
                "messages": HELLO,
                "max_tokens": 50,
                "temperature": 0.2,
                "reasoning_effort": "none",
            },
        )
    ]


async def test_schema_is_sent_and_a_valid_reply_passes() -> None:
    server = FakeServer(v1=v1_reply('{"n": 1}'))

    result = await client(server).chat(HELLO, json_schema=SCHEMA, max_tokens=50, temperature=0)

    assert json.loads(result.text) == {"n": 1}
    response_format = server.requests[0][1]["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["schema"] == SCHEMA


@pytest.mark.parametrize("ignored", ["Sure! Here it is.", '{"n": "one"}', '{"n": 1, "extra": 2}'])
async def test_falls_back_to_ollama_format_when_the_schema_is_ignored(ignored: str) -> None:
    server = FakeServer(v1=v1_reply(ignored), api=api_reply('{"n": 2}'))

    result = await client(server).chat(HELLO, json_schema=SCHEMA, max_tokens=50, temperature=0)

    assert json.loads(result.text) == {"n": 2}
    assert server.paths == ["/v1/chat/completions", "/api/chat"]
    assert server.requests[1][1]["format"] == SCHEMA


async def test_bad_json_is_an_error_when_the_server_is_not_ollama() -> None:
    server = FakeServer(v1=v1_reply('{"n": "one"}'))

    with pytest.raises(ModelOutputError, match=r"\$\.n: 'one' is not of type 'integer'"):
        await client(server).chat(HELLO, json_schema=SCHEMA, max_tokens=50, temperature=0)


async def test_bad_json_is_an_error_when_the_fallback_fails_too() -> None:
    server = FakeServer(v1=v1_reply("no"), api=api_reply("still no"))

    with pytest.raises(ModelOutputError, match="not valid JSON"):
        await client(server).chat(HELLO, json_schema=SCHEMA, max_tokens=50, temperature=0)


async def test_context_goes_to_ollama_and_long_prompts_must_not_be_cut() -> None:
    server = FakeServer(api=api_reply("hello"))

    result = await client(server, context=16384).chat(HELLO, max_tokens=50, temperature=0.2)

    assert (result.text, result.tokens_in, result.tokens_out) == ("hello", 12, 3)
    path, body = server.requests[0]
    assert path == "/api/chat"
    assert body["truncate"] is False
    assert body["think"] is False
    assert body["options"] == {"num_predict": 50, "temperature": 0.2, "num_ctx": 16384}


async def test_thinking_can_be_left_on() -> None:
    server = FakeServer(v1=v1_reply("hi"), api=api_reply("hi"))

    await client(server, thinking=True).chat(HELLO, max_tokens=50, temperature=0)
    await client(server, thinking=True, context=2048).chat(HELLO, max_tokens=50, temperature=0)

    assert "reasoning_effort" not in server.requests[0][1]
    assert server.requests[1][1]["think"] is True


@pytest.mark.parametrize("context", [None, 8192])
async def test_a_reply_cut_off_by_max_tokens_is_an_error(context: int | None) -> None:
    server = FakeServer(v1=v1_reply("def f(", "length"), api=api_reply("def f(", "length"))

    with pytest.raises(ModelOutputError, match="max_tokens=5"):
        await client(server, context=context).chat(HELLO, max_tokens=5, temperature=0)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (httpx.Response(400, json={"error": "request exceeds the context size"}), "context size"),
        (httpx.Response(500, json={"error": {"message": "out of memory"}}), "out of memory"),
        (httpx.Response(502, text="Bad Gateway"), "HTTP 502 Bad Gateway"),
        (httpx.Response(200, text="<html>"), "didn't answer with JSON"),
        ({"unexpected": True}, "Unexpected reply"),
    ],
    ids=["Ollama error", "OpenAI error", "proxy page", "not JSON", "wrong shape"],
)
async def test_server_problems_are_readable(reply: Any, expected: str) -> None:
    with pytest.raises(ModelError, match=expected):
        await client(FakeServer(v1=reply)).chat(HELLO, max_tokens=5, temperature=0)


@pytest.mark.parametrize(
    ("error", "expected"),
    [(httpx.ConnectError("refused"), "Is Ollama"), (httpx.ReadTimeout("slow"), "too long")],
    ids=["server is off", "server is slow"],
)
async def test_connection_problems_are_readable(error: Exception, expected: str) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise error

    with pytest.raises(ModelError, match=expected):
        await client(broken).chat(HELLO, max_tokens=5, temperature=0)


async def test_fake_client_replies_in_order_and_records_requests() -> None:
    fake = FakeModelClient(["first", ModelError("down"), "second"])

    first = await fake.chat(HELLO, max_tokens=5, temperature=0)
    with pytest.raises(ModelError, match="down"):
        await fake.chat(HELLO, max_tokens=6, temperature=0)
    second = await fake.chat(HELLO, max_tokens=7, temperature=0)

    assert (first.text, second.text) == ("first", "second")
    assert [request.max_tokens for request in fake.requests] == [5, 6, 7]
    assert fake.requests[0].messages == HELLO


async def test_fake_client_complains_when_the_script_runs_out() -> None:
    with pytest.raises(AssertionError, match="request 1"):
        await FakeModelClient([]).chat(HELLO, max_tokens=5, temperature=0)


async def test_fake_client_checks_schemas_like_the_real_one() -> None:
    with pytest.raises(ModelOutputError):
        await FakeModelClient(["{}"]).chat(HELLO, json_schema=SCHEMA, max_tokens=5, temperature=0)
