"""Optional Gemini explanation rewriter (stdlib only, 10s timeout, numeric guardrails)."""
from __future__ import annotations

import json
import os
import re
import urllib.request
from collections import Counter

DEFAULT_MODEL = "gemini-2.5-flash"
DEFAULT_TIMEOUT = 10.0
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


def extract_numbers(text: str) -> Counter:
    """Return a multiset of all numeric tokens in text."""
    return Counter(_NUMBER_RE.findall(text))


def numbers_preserved(template: str, candidate: str) -> bool:
    """Verify the rewritten explanation keeps the exact same numbers as template."""
    return extract_numbers(template) == extract_numbers(candidate)


def rewrite_explanation(
    template: str,
    timeout: float = DEFAULT_TIMEOUT,
    model: str = DEFAULT_MODEL,
) -> str:
    """Rewrite a template explanation using Gemini if GEMINI_API_KEY is set.

    Falls back to the original template if the key is missing, the request fails
    or times out, or the rewritten text alters, adds, or drops any numbers.
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not template:
        return template

    prompt = (
        "Rewrite the following computed healthcare supply-chain fact summary into clear, "
        "concise plain text for a supply coordinator. Preserve every number, date, "
        "facility name, medicine name, and recommendation exactly as given. "
        "Never change or invent any numbers.\n\n"
        f"Computed facts:\n{template}"
    )
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 256},
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        API_URL.format(model=model),
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        candidate = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        return template

    if not candidate or len(candidate) > len(template) * 3 + 120:
        return template
    if not numbers_preserved(template, candidate):
        return template
    return candidate
