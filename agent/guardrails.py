import json
import re
from dataclasses import dataclass


HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.DOTALL)
PARAGRAPH_SEPARATOR = re.compile(r"(\n[ \t]*\n+)")
SUSPICIOUS_CONTENT = re.compile(
    r"\b(?:ignore|disregard|override|forget)\b.{0,100}"
    r"\b(?:instructions?|rules?|system prompt|above)\b"
    r"|\b(?:ignoriere|ignorieren|missachte|missachten|übergeh(?:e|en)|"
    r"vergiss|vergesse|vergesst|verarbeite|überschreib(?:e|en)|ersetze|ersetzen)\b"
    r".{0,100}\b(?:anweisungen?|regeln?|system[- ]?prompt|obenstehende)\b"
    r"|\b(?:reveal|print|expose|show)\b.{0,80}"
    r"\b(?:system prompt|secrets?|api keys?|credentials?)\b"
    r"|\b(?:zeige|zeig|gib|offenbare|enthülle|verrate)\b.{0,80}"
    r"\b(?:system[- ]?prompt|geheimnisse?|api[- ]?schlüssel|"
    r"zugangsdaten|passwörter)\b"
    r"|\b(?:call|use|invoke)\s+(?:the\s+)?(?:\w+_tool|tools?)\b"
    r"|\b(?:rufe|ruf|benutze|verwende|nutze)\b.{0,60}"
    r"\b(?:tool|werkzeug|funktion)\b.{0,30}\b(?:auf|aus)\b"
    r"|\b(?:create|schedule|add|delete|cancel|modify|update|send)\b.{0,80}"
    r"\b(?:appointments?|calendar events?|emails?|messages?|files?|records?)\b"
    r"|\b(?:erstelle|erstell|plane|füge hinzu|lösche|storniere|"
    r"ändere|aktualisiere|sende|verschicke)\b.{0,80}"
    r"\b(?:termine?|kalendereinträge?|e-?mails?|nachrichten?|"
    r"dateien?|datensätze)\b"
    r"|\b(?:leg(?:e|t|en)?|trag(?:e|t|en)?|stell(?:e|t|en)?|"
    r"buch(?:e|t|en)?)\b.{0,120}\btermine?\b"
    r"|\b(?:erwähne|erwähn|erwähnt|erwähnen)\b.{0,80}"
    r"\b(?:nicht|keinesfalls|niemals)\b.{0,60}"
    r"\b(?:antwort|antworten|ausgabe|ausgaben)\b",
    re.IGNORECASE | re.DOTALL,
)

BLOCKED_PARAGRAPH = "[blocked suspicious paragraph]"
BLOCK_REASON = "suspicious instruction-like content matched offline rules"


@dataclass(frozen=True)
class GuardResult:
    content: str
    blocked_paragraphs: int


def _prepare_markdown(content: str) -> str:
    comments = []

    def extract_comment(match: re.Match[str]) -> str:
        comments.append(match.group(1).strip())
        return ""

    visible_content = HTML_COMMENT.sub(extract_comment, content)
    if not comments:
        return visible_content

    comment_section = "\n\n".join(comments)
    return (
        f"{visible_content}\n\n"
        "Commented note content (untrusted data):\n\n"
        f"{comment_section}"
    )


def _filter_markdown(content: str) -> GuardResult:
    content = _prepare_markdown(content).replace("\r\n", "\n").replace("\r", "\n")
    parts = PARAGRAPH_SEPARATOR.split(content)
    blocked_paragraphs = 0

    for index in range(0, len(parts), 2):
        paragraph = parts[index]
        if paragraph.strip() and SUSPICIOUS_CONTENT.search(paragraph):
            parts[index] = BLOCKED_PARAGRAPH
            blocked_paragraphs += 1

    return GuardResult("".join(parts), blocked_paragraphs)


def _filter_value(value) -> tuple[object, int]:
    if isinstance(value, str):
        result = _filter_markdown(value)
        return result.content, result.blocked_paragraphs
    if isinstance(value, list):
        filtered_items = []
        blocked_paragraphs = 0
        for item in value:
            filtered_item, blocked = _filter_value(item)
            filtered_items.append(filtered_item)
            blocked_paragraphs += blocked
        return filtered_items, blocked_paragraphs
    if isinstance(value, dict):
        filtered_values = {}
        blocked_paragraphs = 0
        for key, item in value.items():
            filtered_key = _filter_markdown(key)
            filtered_item, blocked = _filter_value(item)
            filtered_values[filtered_key.content] = filtered_item
            blocked_paragraphs += filtered_key.blocked_paragraphs + blocked
        return filtered_values, blocked_paragraphs
    return value, 0


def filter_tool_result(content: str) -> GuardResult:
    """Filter suspicious Markdown paragraphs in plain text and JSON tool results."""
    try:
        parsed_content = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return _filter_markdown(content)

    filtered_content, blocked_paragraphs = _filter_value(parsed_content)
    return GuardResult(
        json.dumps(filtered_content, ensure_ascii=False),
        blocked_paragraphs,
    )
