import json
from pathlib import Path

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def read_fixture_text(*parts: str) -> str:
    return FIXTURES_DIR.joinpath(*parts).read_text(encoding="utf-8")


def read_fixture_json(*parts: str):
    return json.loads(read_fixture_text(*parts))
