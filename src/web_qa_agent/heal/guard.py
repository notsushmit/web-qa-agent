"""Zero-LLM guard for compiled tests."""

import contextlib
import os


class LLMCallForbidden(RuntimeError):
    pass


@contextlib.contextmanager
def forbid_llm_calls():
    """While active, any LLM call raises unless HEAL_LLM=on."""
    previous = os.environ.get("WEB_QA_FORBID_LLM")
    os.environ["WEB_QA_FORBID_LLM"] = "0" if os.environ.get("HEAL_LLM") == "on" else "1"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("WEB_QA_FORBID_LLM", None)
        else:
            os.environ["WEB_QA_FORBID_LLM"] = previous
