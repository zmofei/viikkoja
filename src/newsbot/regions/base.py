from newsbot.models import RegionConfig
from newsbot.regions.finland import finland
from newsbot.regions.finland_evening import finland_evening

REGIONS: dict[str, RegionConfig] = {
    "finland": finland,
    "finland-evening": finland_evening,
}


def get_region(slug: str) -> RegionConfig:
    if slug not in REGIONS:
        raise ValueError(f"Unknown region: {slug}. Available: {list(REGIONS.keys())}")
    return REGIONS[slug]
