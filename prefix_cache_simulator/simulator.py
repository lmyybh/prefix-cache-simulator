from dataclasses import asdict, dataclass
from uuid import uuid4

from .cache import RadixCache


class InvalidInput(ValueError):
    """An input length outside the configured context."""


@dataclass(frozen=True)
class Config:
    tokenizer: str
    context_len: int
    capacity_tokens: int | None = None
    page_size: int = 1
    low_hit_threshold: float = 0.2

    tokenizer_workers: int = 2

    def __post_init__(self) -> None:
        if self.tokenizer_workers <= 0:
            raise ValueError("tokenizer_workers must be positive")
        if self.context_len <= 0 or self.page_size <= 0:
            raise ValueError("context_len and page_size must be positive")
        if self.capacity_tokens is not None:
            if self.capacity_tokens <= self.context_len:
                raise ValueError("capacity_tokens must be greater than context_len")
            if self.capacity_tokens % self.page_size:
                raise ValueError("capacity_tokens must be a multiple of page_size")
        if not 0 <= self.low_hit_threshold <= 1:
            raise ValueError("low_hit_threshold must be between 0 and 1")


@dataclass(frozen=True)
class Result:
    sequence_no: int
    request_id: str
    input_tokens: int
    hit_tokens: int
    miss_tokens: int
    hit_rate: float


class Simulator:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.clear()

    def clear(self) -> None:
        self.cache = RadixCache(self.config.page_size, self.config.capacity_tokens)
        self.request_count = 0
        self.input_tokens = 0
        self.hit_tokens = 0
        self.low_hits: list[Result] = []

    def submit(self, tokens: list[int], request_id: str | None = None) -> Result:
        length = len(tokens)
        if not 0 < length <= self.config.context_len:
            raise InvalidInput(
                f"input token count must be between 1 and {self.config.context_len}; "
                f"received {length}"
            )
        hit = self.cache.access(tokens)
        self.request_count += 1
        self.input_tokens += length
        self.hit_tokens += hit
        result = Result(
            self.request_count,
            request_id if request_id is not None else uuid4().hex,
            length,
            hit,
            length - hit,
            hit / length,
        )
        if result.hit_rate < self.config.low_hit_threshold:
            self.low_hits.append(result)
        return result

    def stats(self) -> dict[str, int | float | None]:
        return {
            "request_count": self.request_count,
            "input_tokens": self.input_tokens,
            "hit_tokens": self.hit_tokens,
            "miss_tokens": self.input_tokens - self.hit_tokens,
            "hit_rate": self.hit_tokens / self.input_tokens
            if self.input_tokens
            else None,
            "cached_tokens": self.cache.cached_tokens,
            "cached_pages": self.cache.cached_tokens // self.config.page_size,
            "capacity_tokens": self.config.capacity_tokens,
            "evicted_tokens": self.cache.evicted_tokens,
            "evicted_nodes": self.cache.evicted_nodes,
        }

    def low_hit_page(self, offset: int, limit: int) -> dict:
        return {
            "total": len(self.low_hits),
            "offset": offset,
            "limit": limit,
            "items": [asdict(item) for item in self.low_hits[offset : offset + limit]],
        }
