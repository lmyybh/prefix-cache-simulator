import pytest

from prefix_cache_simulator.simulator import Config, InvalidInput, Simulator


def test_token_weighted_rate():
    sim = Simulator(Config("unused", 2000))
    sim.submit([1] * 1000, "long")
    result = sim.submit([1] * 10, "short")
    assert result.hit_rate == 1
    assert sim.stats()["hit_rate"] == 10 / 1010


def test_low_hit_threshold_is_strict_and_ids_can_repeat():
    sim = Simulator(Config("unused", 20, low_hit_threshold=0.5))
    sim.submit([1, 2], "same")
    result = sim.submit([1, 3], "same")
    assert result.sequence_no == 2
    assert result.hit_rate == 0.5
    page = sim.low_hit_page(0, 1)
    assert page["total"] == 1
    assert page["items"][0]["request_id"] == "same"
    assert sim.low_hit_page(1, 10)["items"] == []


def test_tail_counts_as_miss_and_clear_resets_everything():
    sim = Simulator(Config("unused", 10, 12, 4))
    sim.submit(list(range(10)))
    result = sim.submit(list(range(10)))
    assert result.hit_tokens == 8
    assert result.miss_tokens == 2
    assert result.hit_rate == 0.8
    assert result.request_id
    sim.clear()
    assert sim.stats()["request_count"] == 0
    assert sim.stats()["cached_tokens"] == 0
    assert sim.stats()["hit_rate"] is None
    assert sim.stats()["capacity_tokens"] == 12
    assert sim.low_hits == []
    assert sim.submit([1]).sequence_no == 1


def test_invalid_length_leaves_state_unchanged():
    sim = Simulator(Config("unused", 2))
    sim.submit([1, 2])
    before = sim.stats()
    for tokens in [[], [1, 2, 3]]:
        with pytest.raises(InvalidInput):
            sim.submit(tokens)
        assert sim.stats() == before
    assert sim.submit([1, 2]).sequence_no == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"context_len": 0},
        {"tokenizer_workers": 0},
        {"page_size": 0},
        {"capacity_tokens": 8},
        {"capacity_tokens": 11, "page_size": 2},
        {"low_hit_threshold": -0.1},
        {"low_hit_threshold": float("nan")},
    ],
)
def test_invalid_configuration(kwargs):
    values = {"tokenizer": "unused", "context_len": 8} | kwargs
    with pytest.raises(ValueError):
        Config(**values)
