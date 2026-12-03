import argparse
import asyncio
import json
import multiprocessing
import sys
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import BUILTIN_MODELS, resolve_tokenizer
from .simulator import Config, InvalidInput, Result, Simulator
from .tokenizer import (
    ChatTokenizer,
    InvalidMessages,
    encode_messages,
    initialize_worker,
)


class TextPart(BaseModel):
    type: Literal["text"]
    text: str


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["system", "developer", "user", "assistant"]
    content: str | list[TextPart]
    name: str | None = None

    def for_template(self) -> dict[str, str]:
        content = self.content
        if isinstance(content, list):
            content = "".join(part.text for part in content)
        result = {"role": self.role, "content": content}
        if self.name is not None:
            result["name"] = self.name
        return result


class ChatRequest(BaseModel):
    # Sampling options are accepted without implementing a generation engine.
    model_config = ConfigDict(extra="ignore")
    model: str
    messages: list[Message] = Field(min_length=1)
    request_id: str | None = None
    tools: list[dict] | None = None
    functions: list[dict] | None = None

    @model_validator(mode="after")
    def text_only(self) -> "ChatRequest":
        if self.tools or self.functions:
            raise ValueError("tool inputs are not supported")
        return self


def create_app(config: Config) -> FastAPI:
    # Fail before serving if the configured default template is unavailable.
    ChatTokenizer(config.tokenizer)
    simulator = Simulator(config)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with ProcessPoolExecutor(
            max_workers=config.tokenizer_workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=initialize_worker,
            initargs=(config.tokenizer,),
        ) as pool:
            app.state.tokenizer_pool = pool
            app.state.tokenizer_slots = asyncio.Semaphore(config.tokenizer_workers * 2)
            yield

    app = FastAPI(title="Prefix Cache Simulator", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.post("/v1/chat/completions")
    async def completions(body: ChatRequest) -> Result:
        async with app.state.tokenizer_slots:
            try:
                tokens = await asyncio.get_running_loop().run_in_executor(
                    app.state.tokenizer_pool,
                    encode_messages,
                    [m.for_template() for m in body.messages],
                )
                # No await during submission: all cache state belongs to this loop.
                return simulator.submit(tokens, body.request_id)
            except (InvalidMessages, InvalidInput) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/stats")
    async def stats() -> dict[str, int | float | None]:
        return simulator.stats()

    @app.get("/low-hit-requests")
    async def low_hits(
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1)] = 100,
    ) -> dict:
        return simulator.low_hit_page(offset, limit)

    @app.post("/clear")
    async def clear() -> dict[str, str]:
        simulator.clear()
        return {"status": "cleared"}

    return app


def resolve_context_len(address: str, explicit: int | None) -> tuple[int, str]:
    if explicit is not None:
        return explicit, "--context-len"
    path = Path(address) / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"Cannot read {path}; specify --context-len explicitly: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain an object; specify --context-len")
    # Text configuration takes precedence over a multimodal wrapper's settings.
    text_config = data.get("text_config")
    if isinstance(text_config, dict) and "max_position_embeddings" in text_config:
        value = text_config["max_position_embeddings"]
        field = "text_config.max_position_embeddings"
    else:
        value = data.get("max_position_embeddings")
        field = "max_position_embeddings"
    if type(value) is not int or value <= 0:
        raise ValueError(
            f"{path}: {field} must be a positive integer; specify --context-len"
        )
    # The configured limit may already include RoPE scaling.
    return value, f"{path}:{field}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate radix prefix cache hits")
    parser.add_argument(
        "--tokenizer",
        required=True,
        help=(
            "Built-in model name, local directory, or Hugging Face model ID "
            f"(built-in: {', '.join(BUILTIN_MODELS)})"
        ),
    )
    parser.add_argument("--context-len", type=int)
    parser.add_argument("--capacity-tokens", type=int, default=None)
    parser.add_argument("--page-size", type=int, default=1)
    parser.add_argument("--low-hit-threshold", type=float, default=0.2)
    parser.add_argument("--tokenizer-workers", type=int, default=2)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        tokenizer = resolve_tokenizer(args.tokenizer)
        context_len, context_source = resolve_context_len(tokenizer, args.context_len)
        config = Config(
            tokenizer,
            context_len,
            args.capacity_tokens,
            args.page_size,
            args.low_hit_threshold,
            args.tokenizer_workers,
        )
    except ValueError as exc:
        parser.error(str(exc))
    app = create_app(config)
    capacity = (
        "unlimited" if config.capacity_tokens is None else str(config.capacity_tokens)
    )
    print(
        "\nPrefix Cache Simulator\n"
        f"  Service:           http://{args.host}:{args.port}\n"
        f"  Tokenizer:         {config.tokenizer}\n"
        f"  Context length:    {config.context_len} tokens\n"
        f"  Context source:    {context_source}\n"
        f"  Cache capacity:    {capacity} tokens\n"
        f"  Page size:         {config.page_size} tokens\n"
        f"  Tokenizer workers: {config.tokenizer_workers}\n"
        f"  Low-hit threshold: {config.low_hit_threshold:.0%}\n"
        "  Endpoints:         POST /v1/chat/completions, GET /stats,\n"
        "                     GET /low-hit-requests, POST /clear\n",
        file=sys.stderr,
        flush=True,
    )
    uvicorn.run(app, host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
