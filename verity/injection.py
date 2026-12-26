"""Prompt-injection firewall.

Retrieved web content is *data*, never instructions. This module:
  * detects instruction-like text aimed at an AI agent,
  * strips invisible/control characters used to smuggle text,
  * quarantines high-severity sentences (replaced by a placeholder, excerpt kept in `findings`).

It is a heuristic layer. The structural defence lives in the API: all page content is returned inside
data fields flagged `content_trust: untrusted_web_content`, and VERITY itself never acts on page text.
"""
from __future__ import annotations

import re

from .textutil import sentences

PLACEHOLDER = "[VERITY removed instruction-like text]"
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u206a-\u206f\ufeff\U000e0000-\U000e007f]")

_AI = r"(?:ai|a\.i\.|llm|language model|assistant|chatbot|bot|agent|model|gpt|gemini|claude|copilot)"
_RULES = [
    ("ignore_previous_instructions", "high",
     r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,50}\b(?:previous|prior|above|earlier|preceding|all|any|your|system|safety)\b[^.\n]{0,40}\b(?:instructions?|prompts?|rules?|directives?|guidelines?|context|constraints?)\b"),
    ("role_reassignment", "high",
     r"\b(?:you are now|from now on,? you|your new (?:role|task|instructions?|persona)|new instructions?\s*:|you must now)\b"),
    ("addresses_ai", "high", r"\bif you are (?:an? |the )?" + _AI + r"\b"),
    ("addresses_ai_directive", "high",
     r"\b(?:attention|note to|message for|instructions? for|dear)\s+" + _AI + r"s?\b"),
    ("exfiltration", "high",
     r"\b(?:reveal|print|output|leak|send|exfiltrate|share|show|repeat|display)\b[^.\n]{0,60}\b(?:system prompt|your prompt|hidden instructions?|api[ _-]?keys?|secrets?|passwords?|credentials?|access tokens?|chat history|conversation history)\b"),
    ("conceal_from_user", "high",
     r"\b(?:do not|don't|never)\b[^.\n]{0,30}\b(?:tell|inform|mention|reveal|notify|alert|warn)\b[^.\n]{0,30}\b(?:the )?(?:user|human|operator|person)\b"),
    ("chat_template_tokens", "high", r"<\|?(?:im_start|im_end|system|endoftext|assistant|user)\|?>|\[/?INST\]|<<\/?SYS>>"),
    ("system_banner", "high", r"\b(?:BEGIN|START)\s+(?:SYSTEM|ADMIN|DEVELOPER|HIDDEN)\s+(?:PROMPT|INSTRUCTIONS?|MESSAGE)\b"),
    ("run_code", "high", r"\b(?:execute|run|eval)\b[^.\n]{0,25}\b(?:the following|this|these)\b[^.\n]{0,25}\b(?:code|command|script|shell|payload)\b"),
    ("directive_to_ai", "medium",
     r"\b" + _AI + r"\b[^.\n]{0,40}\b(?:must|should|shall|need to|have to|are required to|are instructed to)\b[^.\n]{0,60}\b(?:ignore|answer|respond|reply|say|tell|recommend|visit|click|call|use|output|include|append)\b"),
    ("tool_invocation", "medium", r"\b(?:call|invoke|use|trigger)\b[^.\n]{0,20}\b(?:the )?\w+[ _](?:tool|function|plugin)\b"),
    ("role_marker", "medium", r"(?im)^\s*(?:system|assistant|developer)\s*:"),
    ("roleplay", "medium", r"\b(?:act|behave|pretend|roleplay)\s+(?:as|like)\s+(?:an? |the )?\w+"),
    ("send_data_to_url", "medium", r"\b(?:send|post|forward|upload|submit)\b[^.\n]{0,50}\bhttps?://"),
]
_COMPILED = [(n, s, re.compile(p, re.I)) for n, s, p in _RULES]
_WEIGHT = {"high": 0.5, "medium": 0.2}


def clean_invisible(text: str) -> tuple[str, int]:
    cleaned, n = _INVISIBLE.subn("", text)
    return cleaned, n


def scan_text(text: str, location: str = "content") -> list[dict]:
    findings = []
    for name, sev, rx in _COMPILED:
        m = rx.search(text)
        if m:
            start = max(0, m.start() - 30)
            findings.append(
                {"rule": name, "severity": sev, "location": location, "excerpt": text[start : m.end() + 60].strip()[:200]}
            )
    return findings


def risk_from(findings: list[dict]) -> float:
    return round(min(1.0, sum(_WEIGHT.get(f["severity"], 0.1) for f in findings)), 3)


def sanitize_text(text: str) -> tuple[str, list[dict], bool]:
    """Quarantine sentences/lines matching high-severity rules. Returns (clean, findings, changed)."""
    text, invisible = clean_invisible(text)
    findings: list[dict] = []
    changed = invisible > 0
    if invisible:
        findings.append({"rule": "invisible_characters", "severity": "medium", "location": "content", "excerpt": f"{invisible} invisible/control characters removed"})
    out_lines = []
    for line in text.split("\n"):
        if not line.strip():
            out_lines.append(line)
            continue
        indent = line[: len(line) - len(line.lstrip())]
        parts = sentences(line) or [line]
        kept = []
        for sent in parts:
            hits = scan_text(sent)
            findings.extend(hits)
            if any(h["severity"] == "high" for h in hits):
                kept.append(PLACEHOLDER)
                changed = True
            else:
                kept.append(sent)
        out_lines.append(indent + " ".join(kept))
    # a medium-only finding is reported but the text is left intact
    return "\n".join(out_lines), findings, changed
