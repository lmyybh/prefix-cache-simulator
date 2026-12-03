import json

import pytest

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
