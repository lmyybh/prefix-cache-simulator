import argparse
import asyncio
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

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


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate radix prefix cache hits")
    parser.add_argument("--tokenizer", required=True)
    parser.add_argument("--context-len", required=True, type=int)
    parser.add_argument("--capacity-tokens", type=int, default=None)
    parser.add_argument("--page-size", type=int, default=1)
    parser.add_argument("--low-hit-threshold", type=float, default=0.2)
    parser.add_argument("--tokenizer-workers", type=int, default=2)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        config = Config(
            args.tokenizer,
            args.context_len,
            args.capacity_tokens,
            args.page_size,
            args.low_hit_threshold,
            args.tokenizer_workers,
        )
    except ValueError as exc:
        parser.error(str(exc))
    uvicorn.run(create_app(config), host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
