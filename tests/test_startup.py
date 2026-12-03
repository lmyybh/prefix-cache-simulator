import json

import pytest

from prefix_cache_simulator.models import BUILTIN_MODELS, resolve_tokenizer
from prefix_cache_simulator.server import resolve_context_len
from prefix_cache_simulator.simulator import Config


@pytest.mark.parametrize(
    ("data", "expected", "field"),
    [
        ({"max_position_embeddings": 8192}, 8192, "max_position_embeddings"),
        (
            {
                "max_position_embeddings": 1024,
                "text_config": {"max_position_embeddings": 32768},
                "rope_scaling": {"factor": 4},
            },
            32768,
            "text_config.max_position_embeddings",
        ),
    ],
)
def test_model_context_len(tmp_path, data, expected, field):
    (tmp_path / "config.json").write_text(json.dumps(data))
    length, source = resolve_context_len(str(tmp_path), None)
    assert length == expected
    assert source == f"{tmp_path / 'config.json'}:{field}"
    with pytest.raises(ValueError, match="greater than context_len"):
        Config(str(tmp_path), length, capacity_tokens=length)


def test_explicit_context_does_not_require_config(tmp_path):
    assert resolve_context_len(str(tmp_path), 4096) == (4096, "--context-len")


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "{",
        "[]",
        "{}",
        '{"max_position_embeddings": true}',
        '{"max_position_embeddings": 0}',
        '{"max_position_embeddings": -1}',
        '{"max_position_embeddings": "8192"}',
        '{"max_position_embeddings": 8192.5}',
        '{"max_position_embeddings": 8192, "text_config": '
        '{"max_position_embeddings": null}}',
    ],
)
def test_invalid_model_config_requires_explicit_limit(tmp_path, raw):
    if raw is not None:
        (tmp_path / "config.json").write_text(raw)
    with pytest.raises(ValueError, match="--context-len"):
        resolve_context_len(str(tmp_path), None)


def test_cli_service_summary_and_import_warnings(tokenizer_path):
    import subprocess
    import sys

    script = """
import sys
from prefix_cache_simulator import server
server.uvicorn.run = lambda *args, **kwargs: None
sys.argv = ["prefix-cache-simulator", "--tokenizer", sys.argv[1],
            "--context-len", "8192", "--page-size", "256",
            "--tokenizer-workers", "4", "--port", "32110"]
server.main()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, tokenizer_path],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "PyTorch was not found" not in result.stderr
    assert "Prefix Cache Simulator" in result.stderr
    assert "http://127.0.0.1:32110" in result.stderr
    assert "8192 tokens" in result.stderr
    assert "unlimited tokens" in result.stderr
    assert "Tokenizer workers: 4" in result.stderr


def test_tokenizer_warning_filter_preserves_other_diagnostics(capsys):
    import logging

    from prefix_cache_simulator.tokenizer import TokenizerLogFilter

    logger = logging.Logger("test")
    logger.addFilter(TokenizerLogFilter())
    logger.addHandler(logging.StreamHandler())
    logger.warning(
        "You are using a model of type `deepseek_v41` to instantiate "
        "a model of type ``. This may be expected"
    )
    logger.warning("Another tokenizer warning")
    logger.error("Tokenizer load failed")
    output = capsys.readouterr().err
    assert "deepseek_v41" not in output
    assert "Another tokenizer warning" in output
    assert "Tokenizer load failed" in output


@pytest.mark.parametrize(
    "address", ["./DeepSeek-V4.1-Flash", "/tmp/model", "org/model"]
)
def test_unregistered_tokenizer_address_is_preserved(address):
    assert resolve_tokenizer(address) == address


def test_missing_builtin_directory_fails_without_remote_fallback(tmp_path, monkeypatch):
    monkeypatch.setitem(BUILTIN_MODELS, "DeepSeek-V4.1-Flash", tmp_path / "missing")
    with pytest.raises(ValueError, match="Built-in model .* directory is missing"):
        resolve_tokenizer("DeepSeek-V4.1-Flash")


@pytest.mark.parametrize("name", ["DeepSeek-V4.1-Flash", "DeepSeek-V4.1-Flash-1017"])
def test_builtin_cli_from_another_directory(tmp_path, name):
    import subprocess
    import sys

    script = """
import sys
from fastapi.testclient import TestClient
from prefix_cache_simulator import server

builtin_name = sys.argv[1]

def serve(app, **kwargs):
    with TestClient(app) as client:
        body = {"model": builtin_name,
                "messages": [{"role": "user", "content": "你好"}]}
        first = client.post("/v1/chat/completions", json=body)
        second = client.post("/v1/chat/completions", json=body)
        assert first.status_code == second.status_code == 200
        assert first.json()["input_tokens"] > 0
        assert first.json()["hit_tokens"] == 0
        assert second.json()["hit_tokens"] == first.json()["input_tokens"]
        assert client.get("/stats").json()["request_count"] == 2

server.uvicorn.run = serve
sys.argv = ["prefix-cache-simulator", "--tokenizer", builtin_name,
            "--tokenizer-workers", "1"]
server.main()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, name],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert str(BUILTIN_MODELS[name]) in result.stderr
    assert "1048576 tokens" in result.stderr
    assert "config.json:text_config.max_position_embeddings" in result.stderr
