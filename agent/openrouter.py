"""Chat models for OpenRouter and direct OpenAI calls."""

import os
from typing import NamedTuple

from langchain_core.messages import AIMessage, BaseMessage
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# A model at its own default, with no reasoning effort sent, as the backend
# records it. OpenAI's "none" is a real level of its own.
NO_REASONING_EFFORT = "default"
RETRIES = 5


def uses_openai() -> bool:
    return os.getenv("UNDERCOVER_MODEL_PROVIDER") == "openai"


def chat_model(model: str, reasoning_effort: str, timeout: int) -> ChatOpenAI:
    """A chat model at a reasoning effort, giving up on a call after the
    timeout in seconds and retrying it RETRIES times."""
    direct = uses_openai()
    if direct:
        model = model.removeprefix("openai/")
    key = "OPENAI_API_KEY" if direct else "OPENROUTER_API_KEY"
    return ChatOpenAI(
        model=model,
        base_url=OPENAI_BASE_URL if direct else OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ[key]),
        reasoning_effort=(
            None if reasoning_effort == NO_REASONING_EFFORT else reasoning_effort
        ),
        timeout=timeout,
        max_retries=RETRIES,
    )


class Usage(NamedTuple):
    """A model call's tokens and its cost in US dollars."""

    input_tokens: int
    output_tokens: int
    cost: float


def usage_of(reply: BaseMessage) -> Usage:
    """Direct OpenAI replies omit cost. Record zero for unreported charges."""
    if uses_openai() and isinstance(reply, AIMessage) and reply.usage_metadata:
        tokens = reply.usage_metadata
        return Usage(tokens["input_tokens"], tokens["output_tokens"], 0.0)
    usage = reply.response_metadata["token_usage"]
    cost = 0.0 if uses_openai() else usage["cost"]
    return Usage(usage["prompt_tokens"], usage["completion_tokens"], cost)
