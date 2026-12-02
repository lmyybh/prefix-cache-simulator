import random

import pytest

from prefix_cache_simulator.cache import RadixCache


def test_shared_prefix_and_splits():
    cache = RadixCache(1, None)
    assert cache.access([1, 2, 3, 4]) == 0
    assert cache.access([1, 2, 5]) == 2
    assert cache.cached_tokens == 5
    assert cache.access([1, 2]) == 2
    assert cache.access([1, 2, 3, 4]) == 4
    assert cache.access([9, 2, 3]) == 0


def test_page_alignment_and_incomplete_tail():
    cache = RadixCache(4, None)
    tokens = list(range(10))
    assert cache.access(tokens) == 0
    assert cache.cached_tokens == 8
    assert cache.access(tokens) == 8
    assert cache.access([0, 1, 2, 99, 4, 5, 6, 7]) == 0
    assert cache.access([0, 1, 2]) == 0
    assert cache.cached_tokens == 16


def test_lru_and_whole_segment_over_eviction():
    cache = RadixCache(1, 7)
    cache.access([1, 2, 3, 4])
    cache.access([5, 6, 7, 8])
    assert cache.cached_tokens == 4
    assert cache.evicted_tokens == 4
    assert cache.evicted_nodes == 1
    assert cache.access([5, 6, 7, 8]) == 4
    assert cache.access([1, 2, 3, 4]) == 0


def test_partial_match_touches_old_suffix_before_splitting():
    cache = RadixCache(1, 6)
    cache.access([1, 2, 3, 4])
    cache.access([9, 8])
    assert cache.access([1, 2, 7, 6]) == 2
    assert cache.evicted_tokens == 2  # [9, 8], not the touched old suffix [3, 4].
    assert cache.access([1, 2, 3, 4]) == 4


def test_eviction_can_continue_into_newly_exposed_parent():
    cache = RadixCache(1, 5)
    cache.access([1, 2, 3])
    cache.access([1, 2, 4])
    cache.access([9, 8, 7, 6])
    assert cache.cached_tokens == 4
    assert cache.evicted_nodes == 3
    assert cache.evicted_tokens == 4


@pytest.mark.parametrize("page_size", [1, 2, 4])
def test_infinite_cache_against_prefix_set(page_size):
    rng = random.Random(42)
    cache = RadixCache(page_size, None)
    prefixes = set()
    for _ in range(500):
        tokens = [rng.randrange(4) for _ in range(rng.randrange(1, 25))]
        aligned = len(tokens) // page_size * page_size
        expected = max(
            (
                n
                for n in range(page_size, aligned + 1, page_size)
                if tuple(tokens[:n]) in prefixes
            ),
            default=0,
        )
        assert cache.access(tokens) == expected
        prefixes.update(
            tuple(tokens[:n]) for n in range(page_size, aligned + 1, page_size)
        )
        assert cache.cached_tokens == len(prefixes) * page_size


@pytest.mark.parametrize("page_size", [1, 2, 4])
def test_finite_tree_invariants_after_mixed_accesses(page_size):
    rng = random.Random(123)
    cache = RadixCache(page_size, 32)
    for _ in range(500):
        tokens = [rng.randrange(3) for _ in range(rng.randrange(1, 25))]
        hit = cache.access(tokens)
        assert 0 <= hit <= len(tokens)
        assert hit % page_size == 0
        nodes = [cache.root]
        leaves = set()
        total = 0
        while nodes:
            node = nodes.pop()
            for key, child in node.children.items():
                assert child.parent is node
                assert key == child.tokens[:page_size]
                assert len(child.tokens) > 0
                assert len(child.tokens) % page_size == 0
                total += len(child.tokens)
                if not child.children:
                    leaves.add(child)
                nodes.append(child)
        assert total == cache.cached_tokens <= 32
        assert leaves == cache.leaves
