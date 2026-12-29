"""What is really sent to the model providers, and how their answers are read. A local server stands in for them."""

import base64
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agents.llm.anthropic_provider import AnthropicProvider
from agents.llm.base import ProviderError, RunInfo, ToolSpec, model_message
from agents.llm.google_provider import GoogleProvider
from agents.llm.nvidia_provider import NvidiaProvider
from agents.llm.openai_provider import OpenAIProvider
from agents.llm.openrouter_provider import OpenRouterProvider, list_prices
from agents.llm.pricing import UnknownPrice, estimate_cost, price_of

TOOLS = [
    ToolSpec("read_file", "Read a file.", {"type": "object", "properties": {"path": {"type": "string"}}})
]
TRANSCRIPT = [
    {"role": "user", "text": "Go"},
    {"role": "model", "provider": "other", "raw": [], "text": "Looking", "tool_calls": [
        {"id": "c1", "name": "read_file", "input": {"path": "a"}}]},
    {"role": "tool_results", "results": [{"id": "c1", "content": "no such file", "is_error": True}]},
]  # fmt: skip


@pytest.fixture
def server(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"null")
            seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
            status, kind, answer = answers.pop(0)
            self.send_response(status)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    seen: list = []
    answers: list = []
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    monkeypatch.setenv("OPENAI_BASE_URL", url)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", url)
    yield seen, answers
    httpd.shutdown()


def ask(provider, model):
    return provider.complete(
        model=model, system="Rules", transcript=TRANSCRIPT, tools=TOOLS, max_output_tokens=1000, effort="medium", info=RunInfo()
    )  # fmt: skip


def claude(stop, blocks):
    message = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [],
               "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 0}}  # fmt: skip
    events = [{"type": "message_start", "message": message}]
    for index, (start, delta) in enumerate(blocks):
        events += [
            {"type": "content_block_start", "index": index, "content_block": start},
            {"type": "content_block_delta", "index": index, "delta": delta},
            {"type": "content_block_stop", "index": index},
        ]
    usage = {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_input_tokens": 90,
        "cache_creation_input_tokens": 7,
    }
    events += [
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage},
        {"type": "message_stop"},
    ]
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return 200, "text/event-stream", text.encode()


CALL = (
    {"type": "tool_use", "id": "t1", "name": "read_file", "input": {}},
    {"type": "input_json_delta", "partial_json": '{"path": "README.md"}'},
)
THOUGHT = (
    {"type": "thinking", "thinking": "", "signature": ""},
    {"type": "signature_delta", "signature": "signed"},
)


def test_claude_request_and_reply(server):
    seen, answers = server
    answers.append(claude("tool_use", [THOUGHT, CALL]))
    reply = ask(AnthropicProvider("key"), "claude-opus-5-6")

    path, headers, body = seen[0]
    assert path.startswith("/v1/messages") and headers["authorization"] == "Bearer key"
    assert body["model"] == "claude-opus-5-6" and body["thinking"] == {"type": "adaptive"}
    assert body["output_config"] == {"effort": "medium"} and body["fallbacks"] == "default"
    # These are refused by the model.
    assert not {"temperature", "top_p", "tool_choice", "budget_tokens"} & body.keys()
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][2]["content"][0]["is_error"] is True

    assert reply.stop == "tools" and reply.tool_calls[0].input == {"path": "README.md"}
    assert (reply.usage.input_tokens, reply.usage.cache_read_tokens, reply.usage.cache_write_tokens) == (
        10,
        90,
        7,
    )

    # The model's own words go back unchanged, signature included.
    answers.append(
        claude("end_turn", [({"type": "text", "text": ""}, {"type": "text_delta", "text": "Done"})])
    )
    own = {"role": "model", "provider": "anthropic", "raw": reply.raw, "text": "", "tool_calls": []}
    result = {"role": "tool_results", "results": [{"id": "t1", "content": "hello", "is_error": False}]}
    TRANSCRIPT_2 = [TRANSCRIPT[0], own, result]
    again = AnthropicProvider("key").complete(
        model="claude-opus-5-6", system="Rules", transcript=TRANSCRIPT_2, tools=TOOLS, max_output_tokens=1000,
        effort="medium", info=RunInfo(),
    )  # fmt: skip
    sent = seen[1][2]["messages"][1]["content"]
    assert sent[0]["signature"] == "signed" and sent[1]["input"] == {"path": "README.md"}
    assert again.stop == "done" and again.text == "Done"


@pytest.mark.parametrize(
    ("stop", "expected"),
    [
        ("max_tokens", "truncated"),
        ("refusal", "refused"),
        ("schema_enforcement_failed", "invalid"),
        ("new", "invalid"),
    ],
)
def test_tool_calls_of_an_unfinished_claude_reply_are_not_used(server, stop, expected):
    server[1].append(claude(stop, [CALL]))
    reply = ask(AnthropicProvider("key"), "claude-opus-5-6")
    assert reply.stop == expected and reply.tool_calls == []


@pytest.mark.parametrize(
    ("provider", "model"), [(AnthropicProvider, "claude-opus-5-6"), (OpenAIProvider, "gpt")]
)
@pytest.mark.parametrize(
    ("status", "retryable"), [(401, False), (400, False), (404, False), (529, True), (429, True)]
)
def test_errors_say_whether_waiting_helps(server, provider, model, status, retryable):
    error = json.dumps({"type": "error", "error": {"type": "x", "message": "no"}}).encode()
    server[1].extend([(status, "application/json", error)] * 5)
    client = provider("key")
    client._client = client._client.with_options(max_retries=0)
    with pytest.raises(ProviderError) as caught:
        ask(client, model)
    assert caught.value.retryable is retryable


def test_openai_request_and_reply(server):
    seen, answers = server
    output = [
        {
            "type": "function_call",
            "id": "f",
            "call_id": "t1",
            "name": "read_file",
            "arguments": '{"path": "a"}',
            "status": "completed",
        }
    ]
    usage = {"input_tokens": 100, "output_tokens": 5, "total_tokens": 105, "input_tokens_details": {"cached_tokens": 40},
             "output_tokens_details": {"reasoning_tokens": 0}}  # fmt: skip
    response = {"id": "r", "object": "response", "created_at": 1, "model": "gpt", "output": output, "status": "completed",
                "usage": usage, "parallel_tool_calls": True, "tool_choice": "auto", "tools": []}  # fmt: skip
    answers.append((200, "application/json", json.dumps(response).encode()))
    reply = ask(OpenAIProvider("key"), "gpt")
    body = seen[0][2]
    assert body["store"] is False and body["instructions"] == "Rules"
    assert [i.get("type", i.get("role")) for i in body["input"]] == [
        "user",
        "assistant",
        "function_call",
        "function_call_output",
    ]
    assert body["input"][3]["output"].startswith("ERROR: ")
    assert reply.stop == "tools" and reply.tool_calls[0].id == "t1"
    assert (reply.usage.input_tokens, reply.usage.cache_read_tokens) == (60, 40)


def gemini(parts, reason="STOP", **extra):
    body = {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": reason}],
            "usageMetadata": {"promptTokenCount": 100, "cachedContentTokenCount": 40, "candidatesTokenCount": 5,
                              "thoughtsTokenCount": 20}} | extra  # fmt: skip
    return 200, "application/json", json.dumps(body).encode()


GEMINI_CALLS = [
    {"text": "Looking"},
    {"functionCall": {"id": "g1", "name": "read_file", "args": {"path": "a"}}, "thoughtSignature": "c2lnbmVk+/8="},
    {"functionCall": {"name": "read_file", "args": {"path": "b"}}},
]  # fmt: skip


def test_gemini_request_and_reply(server):
    seen, answers = server
    answers += [gemini(GEMINI_CALLS), gemini([{"text": "Done"}])]
    provider = GoogleProvider("key")
    strict = ToolSpec("read_file", "Read a file.", {
        "type": "object", "required": ["title"], "additionalProperties": False,
        "properties": {"title": {"type": "string", "pattern": "^a", "maxLength": 9}, "pattern": {"const": "x"}},
    })  # fmt: skip
    reply = provider.complete(
        model="gemini-3.8-flash", system="Rules", transcript=TRANSCRIPT, tools=[strict], max_output_tokens=1000,
        effort="xhigh", info=RunInfo(),
    )  # fmt: skip
    path, headers, body = seen[0]
    assert path.endswith("/models/gemini-3.8-flash:generateContent") and headers["x-goog-api-key"] == "key"
    assert body["systemInstruction"]["parts"][0]["text"] == "Rules"
    assert body["generationConfig"] == {
        "maxOutputTokens": 1000,
        "thinkingConfig": {"thinking_level": "HIGH"},
    }
    # Only documented schema keywords are sent, but a property may have the name of one.
    assert body["tools"][0]["functionDeclarations"][0]["parameters_json_schema"] == {
        "type": "object",
        "required": ["title"],
        "additionalProperties": False,
        "properties": {"title": {"type": "string"}, "pattern": {"enum": ["x"]}},
    }
    # Another provider's call goes with the value Google documents for that.
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    signature = base64.urlsafe_b64decode(body["contents"][1]["parts"][1]["thoughtSignature"])
    assert signature == b"skip_thought_signature_validator"
    answer = body["contents"][2]["parts"][0]["functionResponse"]
    assert answer == {"id": "c1", "name": "read_file", "response": {"error": "no such file"}}

    assert reply.stop == "tools" and reply.text == "Looking"
    assert [c.input for c in reply.tool_calls] == [{"path": "a"}, {"path": "b"}]
    assert (reply.usage.input_tokens, reply.usage.cache_read_tokens, reply.usage.output_tokens) == (
        60,
        40,
        25,
    )

    # Stored as JSON and sent back: signatures unchanged, and an id only where Gemini gave one.
    stored = json.loads(json.dumps(model_message(reply)))
    results = [{"id": c.id, "content": "text", "is_error": False} for c in reply.tool_calls]
    again = provider.complete(
        model="gemini-3.8-flash", system="Rules", tools=TOOLS, max_output_tokens=1000, effort="low", info=RunInfo(),
        transcript=[TRANSCRIPT[0], stored, {"role": "tool_results", "results": results}],
    )  # fmt: skip
    model_turn, result_turn = seen[1][2]["contents"][1:]
    sent = model_turn["parts"][1]["thoughtSignature"]
    assert base64.urlsafe_b64decode(sent) == base64.b64decode(GEMINI_CALLS[1]["thoughtSignature"])
    assert "id" not in model_turn["parts"][2]["functionCall"]
    assert [p["functionResponse"].get("id") for p in result_turn["parts"]] == ["g1", None]
    assert again.stop == "done" and again.text == "Done" and again.tool_calls == []


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (gemini(GEMINI_CALLS, "MAX_TOKENS"), "truncated"),
        (gemini(GEMINI_CALLS, "SAFETY"), "refused"),
        (gemini(GEMINI_CALLS, "MALFORMED_FUNCTION_CALL"), "invalid"),
        (gemini([]), "invalid"),
        (gemini([], candidates=[], promptFeedback={"blockReason": "SAFETY"}), "refused"),
        (gemini([], candidates=[]), "invalid"),
    ],
)
def test_tool_calls_of_an_unfinished_gemini_reply_are_not_used(server, answer, expected):
    server[1].append(answer)
    reply = ask(GoogleProvider("key"), "gemini-3.8-flash")
    assert reply.stop == expected and reply.tool_calls == []


@pytest.mark.parametrize(
    ("status", "retryable"), [(400, False), (403, False), (404, False), (429, True), (503, True)]
)
def test_gemini_errors_say_whether_waiting_helps(server, status, retryable):
    error = json.dumps({"error": {"code": status, "message": "no", "status": "X"}}).encode()
    server[1].append((status, "application/json", error))
    with pytest.raises(ProviderError, match="no") as caught:
        ask(GoogleProvider("key", attempts=1), "gemini-3.8-flash")
    assert caught.value.retryable is retryable


@pytest.mark.parametrize(("quota", "retryable"), [("PerDay", False), ("PerMinute", True)])
def test_gemini_daily_limit_is_not_waited_for(server, quota, retryable):
    violation = {"quotaId": f"GenerateRequests{quota}PerProjectPerModel-FreeTier", "quotaValue": "20"}
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [violation]}]
    error = {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED", "details": details}}
    server[1].append((429, "application/json", json.dumps(error).encode()))
    with pytest.raises(ProviderError) as caught:
        ask(GoogleProvider("key", attempts=1), "gemini-helium")
    assert caught.value.retryable is retryable
    assert ("20 requests a day" in str(caught.value)) is not retryable


def test_a_run_started_with_gemini_can_go_on_with_openrouter(server):
    seen, answers = server
    answers += [gemini(GEMINI_CALLS), routed({"content": "Done"}, "stop")]
    reply = ask(GoogleProvider("key"), "gemini-helium")
    stored = json.loads(json.dumps(model_message(reply)))
    results = [{"id": c.id, "content": "text", "is_error": False} for c in reply.tool_calls]
    openrouter().complete(
        model="anthropic/claude-opus-5.6", system="Rules", tools=TOOLS, max_output_tokens=1000, effort="low",
        info=RunInfo(), transcript=[TRANSCRIPT[0], stored, {"role": "tool_results", "results": results}],
    )  # fmt: skip
    _, _, assistant, first, second = seen[1][2]["messages"]
    assert assistant["content"] == "Looking" and "reasoning_details" not in assistant
    assert [c["id"] for c in assistant["tool_calls"]] == [first["tool_call_id"], second["tool_call_id"]]


CLAUDE = ("anthropic:claude-opus-5-6", "anthropic:claude-haiku-5-5")
GEMINI = ("google:gemini-helium", "google:gemini-3.5-flash-lite")
NVIDIA = ("nvidia:nvidia/nemotron-3-ultra-550b-a55b", "nvidia:nvidia/nemotron-3.5-lightning-30b-a3b")
ROUTED = ("openrouter:anthropic/claude-opus-5.6", "openrouter:anthropic/claude-haiku-5.5")


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ({}, CLAUDE),
        ({"GEMINI_API_KEY": "g"}, GEMINI),
        ({"GOOGLE_API_KEY": "g", "ANTHROPIC_API_KEY": "", "MODEL_PROVIDER": ""}, GEMINI),
        ({"OPENROUTER_API_KEY": "o"}, ROUTED),
        ({"NVIDIA_API_KEY": "n"}, NVIDIA),
        ({"NVIDIA_API_KEY": "n", "GEMINI_API_KEY": "g", "MODEL_PROVIDER": "nvidia"}, NVIDIA),
        ({"GEMINI_API_KEY": "g", "ANTHROPIC_API_KEY": "a"}, CLAUDE),
        ({"GEMINI_API_KEY": "g", "ANTHROPIC_API_KEY": "a", "MODEL_PROVIDER": "google"}, GEMINI),
        ({"GEMINI_API_KEY": "g", "MODEL_PLANNING": "google:gemini-4-argon"}, ("google:gemini-4-argon", GEMINI[1])),
    ],
)  # fmt: skip
def test_the_default_models_follow_the_key(monkeypatch, given, expected):
    from backend.config import Settings

    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY", "NVIDIA_API_KEY", "MODEL_PROVIDER",
                 "MODEL_PLANNING", "MODEL_SUMMARY"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    for name, value in given.items():
        monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)
    assert (settings.model_planning, settings.model_summary) == expected
    assert expected is ROUTED or all(price_of(model) for model in expected)


def routed(message, reason="tool_calls"):
    usage = {"prompt_tokens": 100, "completion_tokens": 5, "total_tokens": 105, "cost": 0.0123,
             "prompt_tokens_details": {"cached_tokens": 40, "cache_write_tokens": 10}}  # fmt: skip
    choice = {"index": 0, "finish_reason": reason, "message": {"role": "assistant"} | message}
    body = {
        "id": "r",
        "object": "chat.completion",
        "created": 1,
        "model": "m",
        "choices": [choice],
        "usage": usage,
    }
    return 200, "application/json", json.dumps(body).encode()


ROUTED_CALL = {
    "id": "t1",
    "type": "function",
    "function": {"name": "read_file", "arguments": '{"path": "a"}'},
}


def openrouter():
    return OpenRouterProvider("key", os.environ["OPENAI_BASE_URL"])


def test_openrouter_request_and_reply(server):
    seen, answers = server
    thoughts = [{"type": "reasoning.text", "text": "Hm", "signature": "signed", "index": 0}]
    answers += [
        routed(
            {"content": None, "tool_calls": [ROUTED_CALL], "reasoning_details": thoughts, "reasoning": "Hm"}
        ),
        routed({"content": "Done"}, "stop"),
    ]
    reply = ask(openrouter(), "anthropic/claude-opus-5.6")
    path, headers, body = seen[0]
    assert path == "/chat/completions" and headers["authorization"] == "Bearer key"
    assert body["reasoning"] == {"effort": "medium"} and body["max_tokens"] == 1000
    assert body["cache_control"] == {"type": "ephemeral"}
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "tool"]
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "c1", "content": "ERROR: no such file"}
    assert reply.stop == "tools" and reply.tool_calls[0].input == {"path": "a"}
    usage = reply.usage
    assert (usage.input_tokens, usage.cache_read_tokens, usage.cache_write_tokens) == (50, 40, 10)
    # The exact charge wins over the price list.
    assert estimate_cost("openrouter:anything", usage) == 0.0123

    stored = json.loads(json.dumps(model_message(reply)))
    result = {"role": "tool_results", "results": [{"id": "t1", "content": "text", "is_error": False}]}
    again = openrouter().complete(
        model="google/gemini-helium", system="Rules", transcript=[TRANSCRIPT[0], stored, result], tools=TOOLS,
        max_output_tokens=1000, effort="low", info=RunInfo(),
    )  # fmt: skip
    assert "cache_control" not in seen[1][2]
    sent = {"role": "assistant", "tool_calls": [ROUTED_CALL], "reasoning_details": thoughts}
    assert seen[1][2]["messages"][2] == sent
    assert again.stop == "done" and again.text == "Done"


@pytest.mark.parametrize(
    ("reason", "message", "expected"),
    [
        ("length", {"content": None, "tool_calls": [ROUTED_CALL]}, "truncated"),
        ("content_filter", {"content": "", "tool_calls": [ROUTED_CALL]}, "refused"),
        ("stop", {"content": ""}, "invalid"),
    ],
)
def test_tool_calls_of_an_unfinished_openrouter_reply_are_not_used(server, reason, message, expected):
    server[1].append(routed(message, reason))
    reply = ask(openrouter(), "m")
    assert reply.stop == expected and reply.tool_calls == []


@pytest.mark.parametrize(("inside", "code", "retryable"), [
    (False, 401, False), (False, 402, False), (False, 429, True), (False, 502, True),
    (True, 402, False), (True, 502, True), (True, None, True),
])  # fmt: skip
def test_openrouter_errors_say_whether_waiting_helps(server, inside, code, retryable):
    problem = {"error": {"code": code, "message": "no"}} if code else {}
    server[1].append(
        (200 if inside else code, "application/json", json.dumps({"id": "r", **problem}).encode())
    )
    provider = openrouter()
    provider._client = provider._client.with_options(max_retries=0)
    with pytest.raises(ProviderError) as caught:
        ask(provider, "m")
    assert caught.value.retryable is retryable


def pieces(*deltas, reason="tool_calls"):
    chunks = [{"choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in deltas]
    chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]})
    chunks.append({"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13}})
    head = {"id": "r", "object": "chat.completion.chunk", "created": 1, "model": "m"}
    lines = "".join(f"data: {json.dumps(head | c)}\n\n" for c in chunks)
    return 200, "text/event-stream", (lines + "data: [DONE]\n\n").encode()


def call_piece(index, text, **more):
    return {
        "tool_calls": [{"index": index, "function": {"arguments": text} | more.pop("function", {}), **more}]
    }


NVIDIA_PIECES = [
    {"role": "assistant", "content": "", "reasoning_content": "H"},
    {"reasoning_content": "m"},
    call_piece(0, "", id="t1", type="function", function={"name": "read_file"}),
    call_piece(0, '{"path": '),
    call_piece(0, '"a"}'),
    call_piece(1, '{"path": "b"}', id="t2", type="function", function={"name": "read_file", "arguments": '{"path": "b"}'}),
]  # fmt: skip


def nvidia():
    return NvidiaProvider("key", os.environ["OPENAI_BASE_URL"], interval=0)


def test_nvidia_request_and_reply(server):
    seen, answers = server
    answers += [pieces(*NVIDIA_PIECES), pieces({"content": "Do"}, {"content": "ne"}, reason="stop")]
    reply = ask(nvidia(), "z-ai/glm-5.3")
    body = seen[0][2]
    assert body["stream"] is True and body["reasoning_effort"] == "high" and body["max_tokens"] == 1000
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "tool"]
    assert reply.stop == "tools" and [c.input for c in reply.tool_calls] == [{"path": "a"}, {"path": "b"}]
    assert (reply.usage.input_tokens, reply.usage.output_tokens) == (9, 4)
    assert estimate_cost("nvidia:z-ai/glm-5.3", reply.usage) == 0

    stored = json.loads(json.dumps(model_message(reply)))
    results = [{"id": c.id, "content": "text", "is_error": False} for c in reply.tool_calls]
    again = nvidia().complete(
        model="nvidia/other", system="Rules", tools=TOOLS, max_output_tokens=1000, effort="low", info=RunInfo(),
        transcript=[TRANSCRIPT[0], stored, {"role": "tool_results", "results": results}],
    )  # fmt: skip
    assert "reasoning_effort" not in seen[1][2]
    turn = seen[1][2]["messages"][2]
    assert turn["reasoning_content"] == "Hm" and turn["tool_calls"][0] == ROUTED_CALL
    assert again.stop == "done" and again.text == "Done"


@pytest.mark.parametrize(
    ("reason", "expected"), [("length", "truncated"), (None, "invalid"), ("content_filter", "refused")]
)
def test_tool_calls_of_an_unfinished_nvidia_reply_are_not_used(server, reason, expected):
    server[1].append(pieces(*NVIDIA_PIECES, reason=reason))
    reply = ask(nvidia(), "m")
    assert reply.stop == expected and reply.tool_calls == []


@pytest.mark.parametrize(
    ("status", "retryable"), [(401, False), (402, False), (422, False), (429, True), (504, True)]
)
def test_nvidia_errors_say_whether_waiting_helps(server, status, retryable):
    server[1].append((status, "application/json", b'{"detail": "no"}'))
    provider = nvidia()
    provider._client = provider._client.with_options(max_retries=0)
    with pytest.raises(ProviderError, match="NVIDIA") as caught:
        ask(provider, "m")
    assert caught.value.retryable is retryable


def test_nvidia_requests_are_spread_and_wait_after_a_refusal(server):
    done = pieces({"content": "Hi"}, reason="stop")
    server[1].extend([done, done, (429, "application/json", b"{}"), done])
    provider = NvidiaProvider("key", os.environ["OPENAI_BASE_URL"], interval=0.2)
    started = time.monotonic()
    with ThreadPoolExecutor(3) as pool:  # three agents at once: four requests, one of them refused
        assert [r.text for r in pool.map(lambda _: ask(provider, "m"), range(3))] == ["Hi"] * 3
    # 0.4 seconds between the first three, and two seconds after the refusal.
    assert time.monotonic() - started >= 2.3


def test_a_retired_nvidia_model_is_replaced(server):
    seen, answers = server
    gone = (410, "application/json", b'{"detail": "end of life"}')
    answers += [gone, pieces({"content": "Hi"}, reason="stop"), pieces({"content": "Hi"}, reason="stop")]
    provider = nvidia()
    for _ in range(2):  # the second time it goes straight to the replacement
        reply = ask(provider, "z-ai/glm-5.3")
        assert reply.text == "Hi" and reply.model == "nvidia/nemotron-3-ultra-550b-a55b"
    ultra = "nvidia/nemotron-3-ultra-550b-a55b"
    assert [body["model"] for _, _, body in seen] == ["z-ai/glm-5.3", ultra, ultra]
    assert "reasoning_effort" not in seen[1][2]
    answers += [gone] * 2
    with pytest.raises(ProviderError, match="no longer offers") as caught:
        ask(provider, "z-ai/glm-5.3")
    assert not caught.value.retryable


def test_openrouter_prices(server):
    models = [
        {"id": "a/b", "pricing": {"prompt": "0.000004", "completion": "0.00002", "input_cache_read": "0.0000002"}},
        {"id": "c/d:free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
    ]  # fmt: skip
    server[1].append((200, "application/json", json.dumps({"data": models}).encode()))
    prices = list_prices(os.environ["OPENAI_BASE_URL"])
    assert prices["a/b"] == pytest.approx({"input": 4.0, "output": 20.0, "cache_read": 0.2})
    assert prices["c/d:free"] == {"input": 0.0, "output": 0.0} and "openrouter/auto" not in prices


def test_a_model_without_a_price_cannot_run():
    with pytest.raises(UnknownPrice, match="MODEL_PRICES"):
        price_of("openai:unknown")


def test_cost():
    from agents.llm.base import Usage

    assert estimate_cost("anthropic:claude-opus-5-6", Usage(1_000_000, 100_000)) == pytest.approx(6.0)
