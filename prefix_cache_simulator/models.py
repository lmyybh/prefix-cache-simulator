from pathlib import Path

from . import model_assets

BUILTIN_MODELS: dict[str, Path] = {
    "DeepSeek-V4.1-Flash": Path(model_assets.__file__).resolve().parent
    / "DeepSeek-V4.1-Flash",
}
BUILTIN_MODELS["DeepSeek-V4.1-Flash-1017"] = BUILTIN_MODELS["DeepSeek-V4.1-Flash"]


def resolve_tokenizer(address: str) -> str:
    """Resolve a built-in name; preserve explicit paths and Hugging Face IDs."""
    path = BUILTIN_MODELS.get(address)
    if path is None:
        return address
    if not path.is_dir():
        raise ValueError(f"Built-in model {address!r} directory is missing: {path}")
    return str(path)
