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
