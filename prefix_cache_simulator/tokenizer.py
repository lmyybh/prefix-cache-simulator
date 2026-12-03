import logging

from jinja2 import TemplateError


class TokenizerLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not (
            record.levelno == logging.WARNING
            and (
                message.startswith("PyTorch was not found. Models won't be available")
                or (
                    message.startswith("You are using a model of type ")
                    and "to instantiate a model of type ``." in message
                )
            )
        )


# Install before importing Transformers, including in spawned workers.
_tokenizer_log_filter = TokenizerLogFilter()
for _logger_name in ("transformers", "transformers.configuration_utils"):
    logging.getLogger(_logger_name).addFilter(_tokenizer_log_filter)


class InvalidMessages(ValueError):
    """The messages cannot be rendered by the configured chat template."""


class ChatTokenizer:
    def __init__(self, address: str) -> None:
        from transformers import AutoTokenizer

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
