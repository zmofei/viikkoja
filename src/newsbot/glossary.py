# ── Proper noun glossary for translation prompts

import json
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).parent / "data"

# Matches Latin-script words (2+ chars), including Finnish diacritics
_FOREIGN_WORD_RE = re.compile(r"[A-ZÄÖÅa-zäöåÜüÉéÈè][A-ZÄÖÅa-zäöåÜüÉéÈè\-]{1,}")
_FOREIGN_NAME_BOUNDARY = r"A-ZÄÖÅa-zäöåÜüÉéÈè"


def load_glossary(region_slug: str) -> dict[str, dict[str, dict]]:
    """Load categorized proper noun glossary for a region.

    Returns a dict of category → {name: {zh, tag}} mappings.
    Returns empty dict if no glossary file exists for the region.
    """
    path = _DATA_DIR / f"glossary_{region_slug}.json"
    if not path.exists():
        return {}
    with open(path) as f:
        return json.load(f)


def all_known_names(glossary: dict[str, dict[str, dict]]) -> set[str]:
    """Collect all known proper noun names from a glossary."""
    names: set[str] = set()
    for entries in glossary.values():
        for name in entries:
            names.add(name)
            # Also add individual words for multi-word names
            for word in name.split():
                if len(word) >= 2:
                    names.add(word)
    return names


def format_glossary_for_text(glossary: dict[str, dict[str, dict]]) -> str:
    """Format glossary for text output: keep all proper nouns in original form.

    Readers live in Finland — Finnish names (cities, companies, orgs) are
    more familiar to them than Chinese transliterations.
    """
    if not glossary:
        return ""

    names = []
    for entries in glossary.values():
        names.extend(entries.keys())

    if not names:
        return ""

    return (
        "\n\nPROPER NOUN RULES:\n"
        "- Keep ALL proper nouns (cities, companies, organizations, people, parties) "
        "in their original Finnish/English spelling.\n"
        "- Do NOT transliterate or translate proper nouns to Chinese. "
        "Write 'Helsinki' not '赫尔辛基', 'Nordea' not '北欧联合银行'.\n"
        "- The readers live in Finland — Finnish names are familiar to them.\n"
        "- Known proper nouns for reference:\n" + "\n".join(f"  {n}" for n in names)
    )


def filter_glossary_cities(
    glossary: dict[str, dict[str, dict]], text: str
) -> dict[str, dict[str, dict]]:
    """Return a copy of the glossary with city entries limited to those mentioned in text.

    Non-city categories (companies, organizations, politicians, parties) are kept in full
    because they're small and high-value. City entries are only included when the name
    actually appears in the article text — avoids dumping all 300+ municipalities.
    """
    result = {}
    for category, entries in glossary.items():
        if category == "cities":
            result[category] = {
                name: info for name, info in entries.items() if name in text
            }
        else:
            result[category] = entries
    return result


def format_glossary_for_audio(glossary: dict[str, dict[str, dict]]) -> str:
    """Format glossary for audio/TTS with TTS-safe spoken forms.

    City names use their Chinese transliterations for clearer speech, while
    organizations and brands can keep the original name plus a short Chinese
    descriptor where useful.
    """
    if not glossary:
        return ""

    lines = []
    for category, entries in glossary.items():
        for name, info in entries.items():
            spoken = _audio_glossary_value(category, name, info)
            if spoken != name:
                lines.append(f"  {name} → {spoken}")

    if not lines:
        return ""

    return (
        "\n\nPROPER NOUN GLOSSARY (for spoken audio):\n"
        "- City and region names should use the Chinese form below in spoken audio.\n"
        "- Organizations and brands can keep the original name plus the short Chinese tag.\n"
        "- For proper nouns NOT listed here, prefer a natural Chinese explanation "
        "over raw Finnish.\n\n" + "\n".join(lines)
    )


def normalize_audio_text(
    text: str,
    glossary: dict[str, dict[str, dict]],
) -> str:
    """Replace glossary names with their TTS-safe spoken forms."""
    if not text or not glossary:
        return text

    normalized = text
    replacements: list[tuple[str, str]] = []
    for category, entries in glossary.items():
        for name, info in entries.items():
            spoken = _audio_glossary_value(category, name, info)
            if spoken != name:
                replacements.append((name, spoken))

    # Replace longer names first so multi-word entries win over partial matches.
    for name, spoken in sorted(replacements, key=lambda item: len(item[0]), reverse=True):
        # Skip if name is already followed by its suffix (avoid "Kela社保局" → "Kela社保局社保局")
        suffix = spoken[len(name) :]
        lookahead = rf"(?!{re.escape(suffix)})" if suffix else ""
        pattern = re.compile(
            rf"(?<![{_FOREIGN_NAME_BOUNDARY}-]){re.escape(name)}{lookahead}(?![{_FOREIGN_NAME_BOUNDARY}-])"
        )
        normalized = pattern.sub(spoken, normalized)

    return normalized


def detect_unknown_names(
    text: str,
    glossary: dict[str, dict[str, dict]],
) -> list[str]:
    """Find Latin-script words in Chinese text that aren't in the glossary."""
    known = all_known_names(glossary)
    # Common words that aren't proper nouns
    skip = {"YLE", "RSS", "EU", "GDP", "CEO", "AI", "IT", "COVID", "NATO", "URL", "N/A"}
    known.update(skip)

    foreign = _FOREIGN_WORD_RE.findall(text)
    unknown = sorted({w for w in foreign if w not in known and len(w) >= 3})
    return unknown


def _audio_glossary_value(category: str, name: str, info: dict[str, str]) -> str:
    zh = info.get("zh", "").strip()
    tag = info.get("tag", "").strip()
    short = info.get("short", "").strip()

    if category == "cities" and zh:
        return f"{zh}{tag}"
    # "short" is the complete TTS-ready spoken form (e.g. "PS正统芬兰人党", "芬兰央行")
    if short:
        return short
    if tag:
        return f"{name}{tag}"
    return name
