# ── LLM-assisted glossary entry suggestions for unknown proper nouns

import json
import logging

from newsbot.config import settings
from newsbot.llm import call_with_retry, get_client

logger = logging.getLogger(__name__)

_VALID_CATEGORIES = {"cities", "companies", "organizations", "politicians", "parties"}

_SYSTEM_PROMPT = """\
You are a bilingual Finnish-Chinese audio editor for a podcast \
targeting Chinese speakers in Finland.

Your task: given Finnish or English proper nouns from Finnish news, produce a "zh" value \
that a Chinese TTS engine can read aloud naturally and intelligibly. \
Finnish TTS handles Finnish words poorly, so every proper noun must be in Chinese characters.

Rules for "zh":
1. CITIES and PERSONAL NAMES: phonetic transliteration into Chinese characters \
   that approximates the Finnish/Swedish pronunciation.
   Finnish pronunciation hints: ä≈a, ö≈o, y≈ü, j≈y, v≈w.
   Use common transliteration conventions for Scandinavian names.
   Examples: Alajärvi→阿拉耶尔维, Tampere→坦佩雷, Petteri Orpo→奥尔波 (surname only), \
Alexander Stubb→斯图布 (surname only)
2. ORGANIZATIONS and PARTIES: semantic Chinese translation where one exists; \
   phonetic only if no established translation.
   Examples: Eduskunta→芬兰议会, Perussuomalaiset→正统芬兰人党, KELA→社会保险局
3. COMPANIES: use the official Chinese name if the company has one; \
   otherwise phonetic transliteration.
   Examples: Nokia→诺基亚, Nordea→北欧联合银行

For each name also return:
- "category": one of "cities", "companies", "organizations", "politicians", "parties"
- "tag": short spoken descriptor appended after the name in audio \
  (e.g. "银行", "公司", "政党", "总理", "部长", "机构"; empty string "" for city names)

Return JSON: {"entries": [{"name": "...", "category": "...", "zh": "...", "tag": "..."}, ...]}

Only include entries you are reasonably confident about. \
Skip names that are too ambiguous or generic to classify reliably."""


def suggest_glossary_entries(names: list[str]) -> list[dict]:
    """Use LLM to suggest {category, zh, tag} for a list of unknown proper nouns."""
    if not names:
        return []

    client = get_client()
    user_msg = (
        "Classify and translate these Finnish/English proper nouns from Finnish news:\n"
        + "\n".join(f"- {n}" for n in names)
    )

    raw = call_with_retry(
        client,
        model=settings.scoring_model,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.2,
        response_format={"type": "json_object"},
    )

    try:
        data = json.loads(raw)
        entries = data.get("entries", [])
    except (json.JSONDecodeError, AttributeError):
        logger.warning("LLM returned unparseable JSON for glossary suggestions")
        return []

    valid = []
    for e in entries:
        if not all(k in e for k in ("name", "category", "zh", "tag")):
            continue
        if e["category"] not in _VALID_CATEGORIES:
            continue
        valid.append(e)

    return valid


def apply_suggestions(glossary_path, suggestions: list[dict]) -> int:
    """Merge suggestions into the glossary JSON file. Returns count of new entries added."""
    with open(glossary_path) as f:
        glossary: dict = json.load(f)

    added = 0
    for entry in suggestions:
        category = entry["category"]
        name = entry["name"]
        if category not in glossary:
            glossary[category] = {}
        if name in glossary[category]:
            continue  # already exists
        glossary[category][name] = {"zh": entry["zh"], "tag": entry["tag"]}
        added += 1

    if added:
        # Sort each category alphabetically
        for cat in glossary:
            glossary[cat] = dict(sorted(glossary[cat].items()))
        with open(glossary_path, "w") as f:
            json.dump(glossary, f, ensure_ascii=False, indent=2)
            f.write("\n")

    return added
