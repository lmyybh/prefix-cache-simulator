from jinja2 import TemplateError
from transformers import AutoTokenizer


class InvalidMessages(ValueError):
    """The messages cannot be rendered by the configured chat template."""


class ChatTokenizer:
    def __init__(self, address: str) -> None:
        self.tokenizer = AutoTokenizer.from_pretrained(address)
        # Resolves the default as well as checking that one actually exists.
        self.tokenizer.get_chat_template()

    def encode(self, messages: list[dict[str, str]]) -> list[int]:
        try:
            return self.tokenizer.apply_chat_template(
                messages, tokenize=True, add_generation_prompt=True, return_dict=False
            )
        except (TemplateError, ValueError) as exc:
            raise InvalidMessages(str(exc)) from exc


_worker_tokenizer: ChatTokenizer | None = None


def initialize_worker(address: str) -> None:
    global _worker_tokenizer
    _worker_tokenizer = ChatTokenizer(address)


def encode_messages(messages: list[dict[str, str]]) -> list[int]:
    assert _worker_tokenizer is not None
    return _worker_tokenizer.encode(messages)
