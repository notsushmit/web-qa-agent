import math


def estimate_tokens(text: str) -> int:
    """Rough token count (about four characters per token), used before a call is made."""
    return math.ceil(len(text) / 4)
