from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {"env_prefix": "NEWSBOT_", "env_file": ".env"}

    gemini_api_key: str = ""  # kept for backward compat
    db_path: Path = Path("data/newsbot.db")
    output_dir: Path = Path("data/output")
    artifacts_dir: Path = Path("data/artifacts")
    published_dedup_db_path: Path = Path("data/output/state/published_dedup.db")
    report_keep_days: int = 7
    published_dedup_keep_days: int = 7
    published_idiom_keep_days: int = 14
    default_region: str = "finland"

    # ── LLM
    scoring_model: str = "gpt-4o-mini"
    scoring_batch_size: int = 20
    min_score: float = 6.0
    max_report_items: int = 20
    max_report_items_per_source: int = 8
    max_report_items_per_source_family: int = 20
    highlights_count: int = 6
    max_per_category: int = 4
    daily_script_provider: str = "anthropic"
    daily_script_openai_model: str = "gpt-4o"
    daily_script_anthropic_model: str = "claude-opus-4-6"
    daily_script_temperature: float = 0.7
    daily_script_recent_context_days: int = 7
    daily_script_recent_context_items_per_day: int = 2

    # ── Site
    base_url: str = "https://viikkoja.fi"

    @field_validator("base_url")
    @classmethod
    def _strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")

    # ── TTS
    tts_voice: str = "zh-CN-XiaoxiaoNeural"

    # ── Unsplash
    unsplash_key: str = ""

    # ── Subscribe
    subscribe_api: str = ""  # CF Worker URL, e.g. https://subscribe.<domain>.workers.dev

    # ── Anthropic (Claude)
    anthropic_api_key: str = ""

    # ── OpenAI
    openai_api_key: str = ""

    # ── Volcengine (ByteDance podcast TTS)
    volcengine_app_id: str = ""
    volcengine_access_token: str = ""

    # ── Research episodes
    episodes_dir: Path = Path("data/episodes")
    research_strong_model: str = "claude-opus-4-6"
    research_cheap_model: str = "gpt-4o"
    research_routine_model: str = "gpt-4o-mini"
    research_max_revisions: int = 3
    research_primary_host_swap_probability: float = 0.08

    # ── Email
    resend_api_key: str = ""
    email_from: str = "周观 <info@viikkoja.fi>"
    email_reply_to: str = ""
    email_enabled: bool = False

    # ── WeChat Official Account (公众号)
    wechat_appid: str = ""
    wechat_appsecret: str = ""

    # ── WeChat group message (群消息)
    group_msg_email: str = ""  # recipient email for daily group message draft


settings = Settings()
