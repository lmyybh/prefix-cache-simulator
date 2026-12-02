"""Radix segments and leaf LRU, following SGLang's radix cache semantics."""

import heapq
from dataclasses import dataclass, field
from itertools import count


@dataclass(eq=False, slots=True)
class Node:
    tokens: tuple[int, ...]
    parent: "Node | None"
    accessed: int
    children: dict[tuple[int, ...], "Node"] = field(default_factory=dict)


class RadixCache:
    def __init__(self, page_size: int, capacity_tokens: int | None) -> None:
        self.page_size = page_size
        self.capacity_tokens = capacity_tokens
        self.clock = count()
        self.root = Node((), None, next(self.clock))
        self.leaves: set[Node] = set()
        self.cached_tokens = 0
        self.evicted_tokens = 0
        self.evicted_nodes = 0

    def _split(self, child: Node, length: int) -> Node:
        parent = child.parent
        assert parent is not None
        prefix = Node(child.tokens[:length], parent, next(self.clock))
        parent.children[prefix.tokens[: self.page_size]] = prefix
        child.tokens = child.tokens[length:]
        child.parent = prefix
        prefix.children[child.tokens[: self.page_size]] = child
        return prefix

    def _walk(self, tokens: tuple[int, ...], *, insert: bool) -> int:
        node = self.root
        accessed = next(self.clock)
        node.accessed = accessed
        offset = 0
        while offset < len(tokens):
            key = tokens[offset : offset + self.page_size]
            child = node.children.get(key)
            if child is None:
                break
            # SGLang touches the old suffix even when matching splits its node.
            child.accessed = accessed
            length = 0
            limit = min(len(child.tokens), len(tokens) - offset)
            while length < limit:
                if child.tokens[length] != tokens[offset + length]:
                    break
                length += 1
            length -= length % self.page_size
            offset += length
            if length < len(child.tokens):
                node = self._split(child, length)
                if not insert:
                    break
            else:
                node = child

        matched = offset
        if insert and offset < len(tokens):
            suffix = tokens[offset:]
            child = Node(suffix, node, next(self.clock))
            node.children[suffix[: self.page_size]] = child
            self.leaves.discard(node)
            self.leaves.add(child)
            self.cached_tokens += len(suffix)
        return matched

    def access(self, tokens: list[int]) -> int:
        length = len(tokens) // self.page_size * self.page_size
        aligned = tuple(tokens[:length])
        hit = self._walk(aligned, insert=False)
        self._walk(aligned, insert=True)
        self._evict()
        return hit

    def _evict(self) -> None:
        if self.capacity_tokens is None or self.cached_tokens <= self.capacity_tokens:
            return
        # Build only on eviction, as SGLang does; no stale heap entries to maintain.
        heap = [(node.accessed, node) for node in self.leaves]
        heapq.heapify(heap)
        while self.cached_tokens > self.capacity_tokens:
            _, node = heapq.heappop(heap)
            parent = node.parent
            assert parent is not None
            del parent.children[node.tokens[: self.page_size]]
            self.leaves.remove(node)
            self.cached_tokens -= len(node.tokens)
            self.evicted_tokens += len(node.tokens)
            self.evicted_nodes += 1
            if parent is not self.root and not parent.children:
                self.leaves.add(parent)
                heapq.heappush(heap, (parent.accessed, parent))
