"""Generate short structured spending insights from expense data via Claude."""

import json
import logging
import os

import anthropic
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

MODEL = "claude-sonnet-4-6"

SYSTEM_PROMPT = (
    "Respond with JSON only, no prose, no code fences. The JSON object must have "
    'exactly two keys: "summary" (a string) and "bullets" (an array of exactly '
    "three strings)."
)

FALLBACK_INSIGHT: dict[str, object] = {
    "summary": "Insights are temporarily unavailable.",
    "bullets": ["Insights are temporarily unavailable."] * 3,
}


def _build_summary(expenses: list[dict]) -> str:
    lines = [
        f"- amount_base_minor={e['amount_base_minor']}, category={e['category']}, status={e['status']}"
        for e in expenses
    ]
    return "\n".join(lines)


def _call_model(client: anthropic.Anthropic, user_content: str) -> str:
    response = client.messages.create(
        model=MODEL,
        max_tokens=256,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_content}],
    )
    return next(
        (block.text for block in response.content if block.type == "text"), ""
    )


def _strip_code_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = text.removeprefix("```json").removeprefix("```")
        text = text.removesuffix("```")
        text = text.strip()
    return text


def _parse_insight(raw: str) -> dict[str, object] | None:
    try:
        data = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError:
        return None

    if not isinstance(data, dict):
        return None
    summary = data.get("summary")
    bullets = data.get("bullets")
    if not isinstance(summary, str):
        return None
    if not isinstance(bullets, list) or len(bullets) != 3:
        return None
    if not all(isinstance(bullet, str) for bullet in bullets):
        return None

    return {"summary": summary, "bullets": bullets}


def generate_insight(expenses: list[dict]) -> dict[str, object]:
    """Ask Claude for a JSON object with a summary and three bullet insights."""
    summary_text = _build_summary(expenses)
    user_content = (
        "Here is a summary of expenses (amount in minor units, category, status):\n\n"
        f"{summary_text}\n\n"
        "Analyze this spending."
    )

    api_key = os.getenv("ANTHROPIC_API_KEY")
    client = anthropic.Anthropic(api_key=api_key.strip() if api_key else None)

    for attempt in range(2):
        try:
            raw = _call_model(client, user_content)
        except anthropic.APIError as exc:
            logger.error("Anthropic API call failed on attempt %d: %s", attempt + 1, exc)
            continue

        parsed = _parse_insight(raw)
        if parsed is not None:
            return parsed
        logger.error("Failed to parse insight JSON on attempt %d: %r", attempt + 1, raw)

    return FALLBACK_INSIGHT
