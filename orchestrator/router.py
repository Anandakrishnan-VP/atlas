# ATLAS — Fast-Path Request Router
# Phase: 2
# Role: Classifies incoming user queries as "simple" (direct single-tool) or "complex" (multi-step planning)
# Depends on: re, typing

import re
from typing import Literal


# Patterns that map directly to single read-only system metrics tool or single test actions
SIMPLE_PATTERNS = [
    r"\b(cpu|memory|ram|system\s+metrics|system\s+usage|hardware\s+usage|resource\s+usage)\b",
    r"\b(check|show|get|what('?s|\s+is))\s+(my\s+)?(cpu|memory|ram|system)\b",
    r"\b(test\s+irreversible(\s+action)?|run\s+test\s+action)\b"
]

# Patterns that indicate multi-step or non-direct reasoning
COMPLEX_INDICATORS = [
    r"\b(and|then|after|summarize|email|send|search|find|analyze|compare|save)\b"
]


def classify_request(user_input: str) -> Literal["simple", "complex"]:
    """
    Returns "simple" when the request maps to a single obvious tool call
    with no dependent multi-step reasoning needed (e.g. "what's my CPU usage").
    Returns "complex" otherwise.
    """
    text = user_input.lower().strip()

    # Check for multi-step indicators first
    for pattern in COMPLEX_INDICATORS:
        if re.search(pattern, text):
            return "complex"

    # Check if query matches simple direct tool query
    for pattern in SIMPLE_PATTERNS:
        if re.search(pattern, text):
            return "simple"

    return "complex"
