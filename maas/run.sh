#!/usr/bin/env bash
set -euo pipefail

args=(--tokenizer DeepSeek-V4.1-Flash --host 0.0.0.0 --port 8000)

# Only forward service settings, not unrelated container environment variables.
for name in TOKENIZER CONTEXT_LEN CAPACITY_TOKENS PAGE_SIZE LOW_HIT_THRESHOLD TOKENIZER_WORKERS HOST PORT; do
    value="${!name:-}"
    if [[ -n "$value" ]]; then
        option=$(printf '%s' "$name" | tr '[:upper:]_' '[:lower:]-')
        args+=("--$option=$value")
    fi
done

# argparse uses the last value, so explicit arguments override the environment.
exec prefix-cache-simulator "${args[@]}" "$@"
