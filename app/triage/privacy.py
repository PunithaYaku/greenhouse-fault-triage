"""Mask personal details before any text leaves this function.

Two layers run in order:
1. Regular expressions for formats we know, including Sri Lankan phone numbers
   and national ID numbers. These work even if AWS is unreachable.
2. The Bedrock guardrail, which also finds names and street addresses.

If layer 2 cannot confirm the text is clean, the foundation model is not called.
"""

from collections import Counter
import re

PATTERNS = (
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("NATIONAL_ID", re.compile(r"\b(?:\d{9}[VvXx]|(?:19|20)\d{10})\b")),
    ("PHONE", re.compile(r"(?<![\d.])(?:\+94|0094|0)[\s-]?\d{2}[\s-]?\d{3}[\s-]?\d{4}(?!\d)")),
    ("PHONE", re.compile(r"(?<!\d)\+\d{1,3}(?:[\s-]?\d{2,4}){3,4}(?!\d)")),
)


def mask_known_formats(text):
    """Return (masked text, how many of each type were masked)."""
    found = Counter()
    for name, pattern in PATTERNS:
        text, count = pattern.subn(f"{{{name}}}", text)
        if count:
            found[name] += count
    return text, found


def contains_known_format(text):
    return any(pattern.search(text) for _, pattern in PATTERNS)
