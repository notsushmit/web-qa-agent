class LLMAgentError(Exception):
    """The LLM layer could not produce a usable answer; the run is an agent error."""


class ChainExhausted(LLMAgentError):
    pass


class InvalidOutput(LLMAgentError):
    pass


class CassetteMiss(Exception):
    """Replay mode found no recording for a request. A test setup problem, so it is loud."""


class ProviderError(Exception):
    """A failed provider call, classified so the client can decide what to do next."""

    def __init__(self, kind: str, message: str, retry_after: float | None = None):
        # kind: rate_limit | quota_exhausted | server | timeout | auth | bad_request
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after
