"""What is really sent to the model providers, and how their answers are read. A local server stands in for them."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agents.llm.anthropic_provider import AnthropicProvider
from agents.llm.base import ProviderError, RunInfo, ToolSpec
from agents.llm.openai_provider import OpenAIProvider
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
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
            status, kind, answer = answers.pop(0)
            self.send_response(status)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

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


def test_a_model_without_a_price_cannot_run():
    with pytest.raises(UnknownPrice, match="MODEL_PRICES"):
        price_of("openai:unknown")


def test_cost():
    from agents.llm.base import Usage

    assert estimate_cost("anthropic:claude-opus-5-6", Usage(1_000_000, 100_000)) == pytest.approx(6.0)
