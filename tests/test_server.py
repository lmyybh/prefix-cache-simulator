from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from transformers import AutoTokenizer

from prefix_cache_simulator.cache import RadixCache
from prefix_cache_simulator.server import create_app
from prefix_cache_simulator.simulator import Config


@pytest.fixture
def client(tokenizer_path):
    with TestClient(create_app(Config(tokenizer_path, 8))) as client:
        yield client


def payload(**extra):
    return {
        "model": "any-model",
        "messages": [{"role": "user", "content": "hello world"}],
        **extra,
    }


def test_real_template_standard_request_and_generation_options(client):
    first = client.post(
        "/v1/chat/completions", json=payload(temperature=0.7, max_tokens=10)
    )
    assert first.status_code == 200
    assert first.json()["input_tokens"] == 4  # role + two words + generation prompt
    assert first.json()["hit_tokens"] == 0
    assert first.json()["request_id"]
    second = client.post(
        "/v1/chat/completions", json=payload(request_id="mine", top_p=0.9)
    )
    assert second.json()["hit_rate"] == 1
    assert second.json()["request_id"] == "mine"
    assert client.get("/stats").json()["hit_rate"] == 0.5
    assert client.get("/low-hit-requests?offset=0&limit=1").json()["total"] == 1


def test_text_parts_are_normalized(client):
    client.post("/v1/chat/completions", json=payload())
    body = payload()
    body["messages"][0]["content"] = [
        {"type": "text", "text": "hello "},
        {"type": "text", "text": "world"},
    ]
    assert client.post("/v1/chat/completions", json=body).json()["hit_rate"] == 1


@pytest.mark.parametrize(
    "body",
    [
        {},
        payload(messages=[]),
        payload(messages=[{"role": "user", "content": 123}]),
        payload(messages=[{"role": "user", "content": "hello " * 20}]),
        payload(messages=[{"role": "developer", "content": "hello"}]),
        payload(messages=[{"role": "user", "content": [{"type": "image_url"}]}]),
        payload(tools=[{"type": "function", "function": {"name": "f"}}]),
        payload(messages=[{"role": "assistant", "content": "", "tool_calls": []}]),
    ],
)
def test_bad_request_preserves_state_and_service_continues(client, body):
    client.post("/v1/chat/completions", json=payload())
    before = client.get("/stats").json()
    assert client.post("/v1/chat/completions", json=body).status_code == 400
    assert client.get("/stats").json() == before
    result = client.post("/v1/chat/completions", json=payload()).json()
    assert result["hit_rate"] == 1
    assert result["sequence_no"] == 2


def test_clear_and_readonly_queries(client):
    client.post("/v1/chat/completions", json=payload())
    before = client.get("/stats").json()
    client.get("/low-hit-requests")
    assert client.get("/stats").json() == before
    assert client.post("/clear").status_code == 200
    assert client.get("/stats").json()["hit_rate"] is None
    assert client.get("/low-hit-requests").json()["items"] == []
    result = client.post("/v1/chat/completions", json=payload()).json()
    assert result["hit_rate"] == 0
    assert result["sequence_no"] == 1


def test_concurrent_connections_are_serialized(client):
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda _: client.post("/v1/chat/completions", json=payload()).json(),
                range(20),
            )
        )
    assert sorted(r["sequence_no"] for r in results) == list(range(1, 21))
    assert sum(r["hit_tokens"] for r in results) == 19 * 4
    assert client.get("/stats").json()["request_count"] == 20


def test_no_default_template_fails_startup(tokenizer_path):
    tokenizer = AutoTokenizer.from_pretrained(tokenizer_path)
    tokenizer.chat_template = None
    # Remove the separately saved template as well as clearing tokenizer config.
    (Path(tokenizer_path) / "chat_template.jinja").unlink()
    tokenizer.save_pretrained(tokenizer_path)
    with pytest.raises(ValueError):
        create_app(Config(tokenizer_path, 8))


def test_zero_tokens_is_400_and_does_not_count(tokenizer_path):
    tokenizer = AutoTokenizer.from_pretrained(tokenizer_path)
    tokenizer.chat_template = "{% for m in messages %}{{ m['content'] }}{% endfor %}"
    tokenizer.save_pretrained(tokenizer_path)
    with TestClient(create_app(Config(tokenizer_path, 8))) as client:
        body = payload(messages=[{"role": "user", "content": ""}])
        assert client.post("/v1/chat/completions", json=body).status_code == 400
        assert client.get("/stats").json()["request_count"] == 0
        assert client.post("/v1/chat/completions", json=payload()).status_code == 200


def test_internal_bug_is_500_instead_of_fabricated_hit(tokenizer_path, monkeypatch):
    def broken_access(self, tokens):
        raise ValueError("internal invariant failure")

    monkeypatch.setattr(RadixCache, "access", broken_access)
    with TestClient(
        create_app(Config(tokenizer_path, 8)), raise_server_exceptions=False
    ) as client:
        assert client.post("/v1/chat/completions", json=payload()).status_code == 500
        assert client.get("/stats").json()["request_count"] == 0


def test_completion_order_and_clear_during_tokenization(tokenizer_path, monkeypatch):
    import asyncio
    from concurrent.futures import Future

    from prefix_cache_simulator import server

    pending = []

    class ControlledPool:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def submit(self, fn, messages):
            future = Future()
            pending.append(future)
            return future

    monkeypatch.setattr(server, "ProcessPoolExecutor", ControlledPool)
    app = create_app(Config(tokenizer_path, 8))
    endpoints = {route.path: route.endpoint for route in app.routes}

    async def scenario():
        async with app.router.lifespan_context(app):
            first = asyncio.create_task(
                endpoints["/v1/chat/completions"](
                    server.ChatRequest(**payload(request_id="first"))
                )
            )
            await asyncio.sleep(0)
            second = asyncio.create_task(
                endpoints["/v1/chat/completions"](
                    server.ChatRequest(**payload(request_id="second"))
                )
            )
            await asyncio.sleep(0)
            pending[1].set_result([1, 2])
            result = await second
            assert result.request_id == "second"
            assert result.sequence_no == 1
            assert result.hit_tokens == 0
            assert (await endpoints["/stats"]())["request_count"] == 1
            await endpoints["/clear"]()
            pending[0].set_result([1, 2])
            result = await first
            assert result.sequence_no == 1
            assert result.hit_tokens == 0

    asyncio.run(scenario())
