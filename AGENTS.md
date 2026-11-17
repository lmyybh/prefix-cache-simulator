# Repository instructions

## Design

Before implementing or changing behavior, read `DESIGN.md` for the service contract and `CONTEXT.md` for domain terminology. Keep these documents aligned with confirmed changes.

## Code style

- Prefer concise, directly readable code and data structures that represent the problem. Store derived values only when they serve a demonstrated performance need.
- Organize code around HTTP/startup configuration, tokenization, radix cache, and simulation/statistics. Choose file boundaries by responsibility and size; one class does not require one file.
- Use direct functions and concrete types. Avoid speculative extension points, abstract base classes, strategy registries, dependency injection frameworks, and controller/service/repository layering.
- Validate external inputs at the boundary. Internal code should rely on explicit invariants rather than repeatedly checking types or nullability.
- Preserve the HTTP 400 behavior specified in `DESIGN.md`. Let internal bugs surface as HTTP 500 with exception logs; never turn them into zero hits, silent cache resets, or successful responses.
- Support the selected implementation path. Add compatibility branches and fallbacks only for a concrete requirement; catch specific expected exceptions rather than broadly catching `Exception`.
- Define HTTP request schemas and simple named types for internal configuration and records. Avoid passing `dict[str, Any]` throughout the code or repeatedly converting records between DTO layers.
- Represent tree nodes directly with parent, children, token segment, and access order. Annotate function signatures and core structures; comments explain algorithm constraints and reasons.
- Use appropriate algorithms without copying the entire tree per request or scanning all historical requests. Add optimizations for measured bottlenecks; keep object pools and asynchronous queues out until needed.
- Test observable matching, splitting, page alignment, eviction, statistics, and error behavior with small token sequences. Use a few integration tests for chat templating and HTTP; avoid getter/forwarding tests and mocks tied to internal call sequences.
