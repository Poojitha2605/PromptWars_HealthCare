"""Optional Gemini LLM integration (stdlib only, 10s timeout, numeric guardrails)."""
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


def _numbers_grounded(source: str, candidate: str, extra_allowed: str = "") -> bool:
    allowed = set(extract_numbers(source)) | set(extract_numbers(extra_allowed))
    return all(num in allowed for num in extract_numbers(candidate))


def _call_gemini(
    prompt: str,
    timeout: float = DEFAULT_TIMEOUT,
    model: str = DEFAULT_MODEL,
) -> str | None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 300},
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
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        return text or None
    except Exception:
        return None


def rewrite_explanation(
    template: str,
    timeout: float = DEFAULT_TIMEOUT,
    model: str = DEFAULT_MODEL,
) -> str:
    """Rewrite computed fact text using Gemini if GEMINI_API_KEY is set.

    Falls back to template if the key is missing, the call fails/times out,
    or the output alters, adds, or drops any numbers.
    """
    if not template:
        return template
    prompt = (
        "Rewrite the following computed healthcare supply-chain fact summary into clear, "
        "concise plain text for a supply coordinator. Preserve every number, date, "
        "facility name, medicine name, and recommendation exactly as given. "
        "Never change or invent any numbers.\n\n"
        f"Computed facts:\n{template}"
    )
    candidate = _call_gemini(prompt, timeout=timeout, model=model)
    if not candidate or len(candidate) > len(template) * 3 + 120:
        return template
    if not numbers_preserved(template, candidate):
        return template
    return candidate


def answer_question(
    question: str,
    report_json: str,
    fallback: str,
    timeout: float = DEFAULT_TIMEOUT,
    model: str = DEFAULT_MODEL,
) -> str:
    """Answer a coordinator question grounded strictly in computed report JSON.

    Falls back to the rule-based answer when GEMINI_API_KEY is missing,
    the request fails/times out, or any ungrounded number appears.
    """
    clean_q = (question or "").strip()[:300]
    if not clean_q:
        return fallback
    prompt = (
        "You are a medicine supply assistant. Answer the question using ONLY the "
        "computed report JSON below. Do not change, round, or invent any numbers, "
        "dates, facility names, or medicines. Keep your answer concise plain text.\n\n"
        f"Question: {clean_q}\n\n"
        f"Report JSON:\n{report_json}"
    )
    candidate = _call_gemini(prompt, timeout=timeout, model=model)
    if not candidate or len(candidate) > 1200:
        return fallback
    if not _numbers_grounded(report_json, candidate, extra_allowed=clean_q):
        return fallback
    return candidate
