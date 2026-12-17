"""Which flow the current task works for. The graph sets it around a flow's work; cassettes use
it to undo a crashed attempt's lookups, the event log to tag events, faults to find triggers."""

import contextvars

current_scope: contextvars.ContextVar[str | None] = contextvars.ContextVar("flow", default=None)
