"""What goes wrong, where and when."""

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

Action = Literal[
    "drop_request",
    "drop_response",
    "delay_request",
    "delay_response",
    "duplicate_request",
    "error_503",
    "kill_before",
    "kill_after",
    "freeze_before",
    "stop_after",
    "clear_context",
]

FOREVER = 2**31  # `times` for a permanent fault


def _regex(value: str) -> str:
    try:
        re.compile(value)
    except re.error as error:
        raise ValueError(f"invalid regex: {error}") from error
    return value


class Fault(BaseModel):
    """Fires on matching requests number `nth` to `nth + times - 1`, counted per token.

    Without a `method` it matches any, so a lookup counts like the action it asks about.

    stop_after freezes the worker once its request took effect. freeze_before does it on arrival,
    and the request takes effect when the freeze ends. In both the answer is in the socket when the
    worker wakes up. If the client timeout ended during the freeze, freeze_before shows it a timeout
    on macOS, and the answer on Linux, where a socket is read before its timeout is looked at.

    `delay_s` is how long delay_request, delay_response and the freezes hold. On kill_before
    it means late delivery: the worker dies at once and its request still reaches the
    upstream `delay_s` later. With 0, kill_before never forwards the request.
    """

    model_config = ConfigDict(extra="forbid")

    match: Annotated[str, AfterValidator(_regex)]  # searched in the path, without the query
    method: str | None = Field(None, pattern="^[A-Z]+$")
    nth: int = Field(1, ge=1)
    action: Action
    delay_s: float = Field(0, ge=0, allow_inf_nan=False)
    times: int = Field(1, ge=1)

    @model_validator(mode="after")
    def _delay_has_a_meaning(self):
        if self.delay_s and self.action not in (
            "delay_request",
            "delay_response",
            "freeze_before",
            "stop_after",
            "kill_before",
        ):
            raise ValueError(f"delay_s has no effect on {self.action}")
        if not self.delay_s and self.action in (
            "delay_request",
            "delay_response",
            "freeze_before",
            "stop_after",
        ):
            raise ValueError(f"{self.action} does nothing without a delay_s")
        return self


class FaultPlan(BaseModel):
    """If several faults fire on one request, the first listed is applied; all of them count it."""

    model_config = ConfigDict(extra="forbid")

    faults: list[Fault]
    latency_ms: int = Field(0, ge=0)  # added before each forwarded request
