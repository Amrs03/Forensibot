"""The real model client, exercised against a mock HTTP transport (no network, no key needed).
This checks what we SEND (tools, caching markers, tool_result messages) and how we PARSE the reply.
It does not prove that a live model plans well; that needs a real key (see README)."""
import json

import httpx

from forensibot.agent import SYSTEM_PROMPT, AnthropicClient, ConfigurationError
from forensibot.config import Settings
from forensibot.tools import TOOL_SCHEMAS


def test_request_shape_and_reply_parsing():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["key"] = request.headers.get("x-api-key")
        return httpx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": [{"type": "thinking", "thinking": "", "signature": "sig-abc"},
                        {"type": "text", "text": "Starting."},
                        {"type": "tool_use", "id": "toolu_1", "name": "get_case_status", "input": {}}],
            "stop_reason": "tool_use", "stop_sequence": None,
            "usage": {"input_tokens": 1200, "output_tokens": 40, "cache_read_input_tokens": 1000,
                      "cache_creation_input_tokens": 0}})

    c = AnthropicClient(Settings(api_key="test-key"), http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    msgs = [{"role": "user", "content": "Goal: triage."}]
    out = c.create(SYSTEM_PROMPT, TOOL_SCHEMAS, msgs)
    b = seen["body"]
    assert b["model"] == "claude-sonnet-5-5" and b["max_tokens"] > 0
    assert [t["name"] for t in b["tools"]] == [t["name"] for t in TOOL_SCHEMAS] and len(b["tools"]) == 9
    assert b["cache_control"] == {"type": "ephemeral"}                       # automatic prompt caching
    assert "never identify" in b["system"] if isinstance(b["system"], str) else "never identify" in b["system"][0]["text"]
    assert b["thinking"] == {"type": "between_tools"} and b["output_config"] == {"effort": "medium"}
    assert "temperature" not in b and "tool_choice" not in b                 # both are rejected by Sonnet 5.5
    assert all("input_schema" in t for t in b["tools"])
    assert seen["key"] == "test-key"
    assert out["stop_reason"] == "tool_use"
    assert out["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-abc"}   # kept, to be passed back unchanged
    assert out["content"][2] == {"type": "tool_use", "id": "toolu_1", "name": "get_case_status", "input": {}}
    assert out["usage"]["cache_read"] == 1000 and out["usage"]["input_tokens"] == 1200


def test_no_key_is_a_configuration_error():
    try:
        AnthropicClient(Settings(api_key=""))
    except ConfigurationError as exc:
        assert "ANTHROPIC_API_KEY" in str(exc)
    else:
        raise AssertionError("expected ConfigurationError")


def test_api_failure_ends_the_run_cleanly(tmp_path, samples):
    """If the API keeps failing, the run ends as 'failed' with a readable reason; nothing crashes."""
    from forensibot.agent import Agent

    def handler(request):
        return httpx.Response(500, json={"type": "error", "error": {"type": "api_error", "message": "boom"}})

    s = Settings(api_key="k", output_dir=tmp_path / "out")
    client = AnthropicClient.__new__(AnthropicClient)
    import anthropic
    client.model = s.model
    client.client = anthropic.Anthropic(api_key="k", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    a = Agent(s, client_factory=lambda: client)
    rid = a.start(samples / "clean_case")
    st = a.store.load_run(rid)["state"]
    assert st["status"] == "failed" and "InternalServerError" in st["error"]
    assert any(e["event"] == "RUN_FAILED" for e in a.store.audit(rid))


def test_thinking_blocks_survive_a_round_trip_through_storage(tmp_path, samples):
    """The second request must carry the first reply's thinking block unchanged (the API requires it)."""
    import json as _json
    from forensibot.agent import Agent
    bodies = []

    def handler(request):
        body = _json.loads(request.content)
        bodies.append(body)
        n = len(bodies)
        if n == 1:
            content = [{"type": "thinking", "thinking": "", "signature": "sig-1"},
                       {"type": "tool_use", "id": "toolu_a", "name": "get_case_status", "input": {}}]
            return httpx.Response(200, json={"id": "m1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
                                  "content": content, "stop_reason": "tool_use", "stop_sequence": None,
                                  "usage": {"input_tokens": 10, "output_tokens": 5}})
        return httpx.Response(200, json={"id": "m2", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
                              "content": [{"type": "text", "text": "I stop here."}], "stop_reason": "refusal",
                              "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5}})

    import anthropic
    s = Settings(api_key="k", output_dir=tmp_path / "out")
    client = AnthropicClient.__new__(AnthropicClient)
    client.model = s.model
    client.client = anthropic.Anthropic(api_key="k", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    a = Agent(s, client_factory=lambda: client)
    rid = a.start(samples / "clean_case")
    second_msgs = bodies[1]["messages"]
    assistant = [m for m in second_msgs if m["role"] == "assistant"][0]["content"]
    assert assistant[0] == {"type": "thinking", "thinking": "", "signature": "sig-1"}
    assert second_msgs[-1]["content"][0]["type"] == "tool_result" and second_msgs[-1]["content"][0]["tool_use_id"] == "toolu_a"
    assert a.store.load_run(rid)["state"]["status"] == "stopped"       # refusal handled, not a crash
