"""One small interface for talking to a local model.

Everything that needs a model depends on `ModelClient`. Real runs use `OpenAICompatClient`;
tests use `FakeModelClient`, so they never need a model or a GPU.
"""

import json
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypedDict

import httpx
import jsonschema
from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)

# A small model on an old CPU can take minutes to answer.
REPLY_TIMEOUT_S = 900
CONNECT_TIMEOUT_S = 5


class ModelError(Exception):
    """The model server can't be reached or refused the request."""


class ModelOutputError(ModelError):
    """The model answered, but the answer can't be used. Asking again may help."""


class Message(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatResult(BaseModel):
    """A model's answer and what it cost."""

    model_config = ConfigDict(frozen=True)

    text: str
    tokens_in: int
    tokens_out: int
    seconds: float


class ModelClient(Protocol):
    async def chat(
        self,
        messages: list[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int,
        temperature: float,
    ) -> ChatResult:
        """Return the model's reply. With `json_schema`, the text is JSON that matches it."""
        ...


@dataclass(frozen=True)
class ChatRequest:
    """One call to `chat`."""

    messages: list[Message]
    json_schema: dict[str, Any] | None
    max_tokens: int
    temperature: float


class OpenAICompatClient:
    """Talks to llama-server or Ollama.

    Requests go to `/v1/chat/completions`, except when `context` is set. Only Ollama needs that:
    its `/v1` endpoint can't set a context size, uses 4096 tokens on most GPUs, and with some
    models silently drops most of a longer prompt. Its native `/api/chat` endpoint can set the
    size and can be told to fail instead.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        context: int | None = None,
        thinking: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.context = context
        self.thinking = thinking
        self._transport = transport

    async def chat(
        self,
        messages: list[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int,
        temperature: float,
    ) -> ChatResult:
        request = ChatRequest(messages, json_schema, max_tokens, temperature)
        if self.context is not None:
            result = await self._chat_ollama(request)
        else:
            result = await self._chat_openai(request)
            if json_schema is not None and find_schema_problem(result.text, json_schema):
                result = await self._retry_with_ollama_format(request, result)
        if json_schema is not None:
            check_schema(result.text, json_schema)
        return result

    async def _retry_with_ollama_format(
        self, request: ChatRequest, first: ChatResult
    ) -> ChatResult:
        """Some Ollama setups ignore `response_format`; the native `format` field is stricter."""
        logger.info("%s ignored the JSON schema; trying Ollama's native endpoint", self.model)
        try:
            return await self._chat_ollama(request)
        except _NotFound:
            return first  # not Ollama, so let the schema check explain what's wrong

    async def _chat_openai(self, request: ChatRequest) -> ChatResult:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": request.messages,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
        }
        if not self.thinking:
            body["reasoning_effort"] = "none"
        if request.json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "reply", "strict": True, "schema": request.json_schema},
            }
        data, seconds = await self._post("/v1/chat/completions", body)
        try:
            choice, usage = data["choices"][0], data.get("usage") or {}
            return _result(
                text=choice["message"]["content"],
                finish_reason=choice.get("finish_reason"),
                tokens_in=usage.get("prompt_tokens", 0),
                tokens_out=usage.get("completion_tokens", 0),
                seconds=seconds,
                max_tokens=request.max_tokens,
            )
        except (KeyError, IndexError, TypeError) as error:
            raise ModelError(f"Unexpected reply from {self.base_url}: {data}") from error

    async def _chat_ollama(self, request: ChatRequest) -> ChatResult:
        options: dict[str, Any] = {
            "num_predict": request.max_tokens,
            "temperature": request.temperature,
        }
        if self.context is not None:
            options["num_ctx"] = self.context
        body: dict[str, Any] = {
            "model": self.model,
            "messages": request.messages,
            "stream": False,
            "think": self.thinking,
            "truncate": False,
            "options": options,
        }
        if request.json_schema is not None:
            body["format"] = request.json_schema
        data, seconds = await self._post("/api/chat", body)
        try:
            return _result(
                text=data["message"]["content"],
                finish_reason=data.get("done_reason"),
                tokens_in=data.get("prompt_eval_count", 0),
                tokens_out=data.get("eval_count", 0),
                seconds=seconds,
                max_tokens=request.max_tokens,
            )
        except (KeyError, TypeError) as error:
            raise ModelError(f"Unexpected reply from {self.base_url}: {data}") from error

    async def _post(self, path: str, body: dict[str, Any]) -> tuple[Any, float]:
        # trust_env=False: never send prompts through a proxy set in the environment.
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(REPLY_TIMEOUT_S, connect=CONNECT_TIMEOUT_S),
            transport=self._transport,
            trust_env=False,
        ) as http:
            started = time.perf_counter()
            try:
                response = await http.post(path, json=body)
            except httpx.TimeoutException as error:
                raise ModelError(f"{self.model} at {self.base_url} took too long.") from error
            except httpx.HTTPError as error:
                raise ModelError(
                    f"Can't reach the model server at {self.base_url}. "
                    "Is Ollama or llama-server running?"
                ) from error
            seconds = time.perf_counter() - started
        if response.is_error:
            message = f"{self.model}: {server_message(response)}"
            unknown_path = response.status_code == httpx.codes.NOT_FOUND
            raise _NotFound(message) if unknown_path else ModelError(message)
        try:
            return response.json(), seconds
        except ValueError as error:
            raise ModelError(f"{self.base_url} didn't answer with JSON.") from error


class FakeModelClient:
    """Returns scripted replies in order and records every request in `requests`.

    A reply can be an exception, which is raised instead. Schemas are checked like the real
    client does, so a test can't pass with a reply the real client would reject.
    """

    def __init__(self, replies: Iterable[str | Exception]) -> None:
        self._replies = iter(replies)
        self.requests: list[ChatRequest] = []

    async def chat(
        self,
        messages: list[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int,
        temperature: float,
    ) -> ChatResult:
        self.requests.append(ChatRequest(list(messages), json_schema, max_tokens, temperature))
        reply = next(self._replies, None)
        if reply is None:
            raise AssertionError(f"No scripted reply left for request {len(self.requests)}")
        if isinstance(reply, Exception):
            raise reply
        if json_schema is not None:
            check_schema(reply, json_schema)
        prompt_length = sum(len(message["content"]) for message in messages)
        return ChatResult(
            text=reply, tokens_in=prompt_length // 4, tokens_out=len(reply) // 4, seconds=0.0
        )


def find_schema_problem(text: str, schema: dict[str, Any]) -> str | None:
    """Say why `text` isn't JSON that matches `schema`, or return None if it is."""
    try:
        jsonschema.validate(json.loads(text), schema)
    except json.JSONDecodeError as error:
        return f"not valid JSON ({error})"
    except jsonschema.ValidationError as error:
        return f"{error.json_path}: {error.message}"
    return None


def check_schema(text: str, schema: dict[str, Any]) -> None:
    problem = find_schema_problem(text, schema)
    if problem:
        raise ModelOutputError(f"The reply doesn't match the JSON schema: {problem}")


def server_message(response: httpx.Response) -> str:
    """Pull the readable part out of an error reply from Ollama or llama-server."""
    try:
        error = response.json()["error"]
        return str(error["message"] if isinstance(error, dict) else error)
    except (ValueError, KeyError, TypeError):
        return f"HTTP {response.status_code} {response.text[:200]}".strip()


class _NotFound(ModelError):
    """HTTP 404: the server has no such endpoint or model."""


def _result(
    *,
    text: str | None,
    finish_reason: str | None,
    tokens_in: int,
    tokens_out: int,
    seconds: float,
    max_tokens: int,
) -> ChatResult:
    # Half a diff or half a JSON object is never useful, so don't pass it on as an answer.
    if finish_reason == "length":
        raise ModelOutputError(f"The reply was cut off at max_tokens={max_tokens}.")
    return ChatResult(text=text or "", tokens_in=tokens_in, tokens_out=tokens_out, seconds=seconds)
