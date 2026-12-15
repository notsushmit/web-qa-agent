"""LLM access: one shared client with fallback, rate limits, a quota ledger and cassettes."""

from web_qa_agent.llm.client import Completion, LLMClient, build_client
from web_qa_agent.llm.config import ChainEntry, LLMConfig, load_config
from web_qa_agent.llm.errors import CassetteMiss, ChainExhausted, InvalidOutput, LLMAgentError
from web_qa_agent.llm.types import Message

__all__ = [
    "CassetteMiss",
    "ChainEntry",
    "ChainExhausted",
    "Completion",
    "InvalidOutput",
    "LLMAgentError",
    "LLMClient",
    "LLMConfig",
    "Message",
    "build_client",
    "load_config",
]
