"""Account for one active invocation of a claim's graph."""

import uuid
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

from langchain_core.messages import AIMessage

from agent import api
from agent.usage import model_usage


@dataclass
class ClaimWork:
    claim_id: str
    run_id: str | None
    thread_id: str
    attempt: int
    segment_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    started: float = field(default_factory=monotonic)

    def identity(self) -> dict[str, Any]:
        """Identify the work segment and the attempt it belongs to."""
        return {
            "segment_id": self.segment_id,
            "run_id": self.run_id,
            "thread_id": self.thread_id,
            "attempt": self.attempt,
        }

    def record_time(self) -> None:
        """Save elapsed work so far, excluding idle time between invocations."""
        api.record_work_time(
            self.claim_id, self.identity() | {"seconds": monotonic() - self.started}
        )

    def record_model(self, reply: AIMessage, model: str) -> None:
        """Save the provider's response usage before continuing the graph."""
        response_id = reply.response_metadata.get("id") or reply.id or str(uuid.uuid4())
        api.record_model_usage(
            self.claim_id,
            self.identity()
            | {"response_id": response_id, "model": model}
            | model_usage(reply, model),
        )
        self.record_time()
