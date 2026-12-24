from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = f"sqlite+aiosqlite:///{(ROOT / 'ndr.db').as_posix()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ROOT / ".env"), extra="ignore")

    # --- TMS ---
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""  # default tenant for the poller / ops console
    tms_rate_per_min: int = 28  # stay under the 30/min hard limit
    tms_timeout_s: float = 12.0
    tms_write_budget_s: float = 45.0  # total time a single write may take inside a turn
    tms_max_attempts: int = 6

    # --- App ---
    database_url: str = DEFAULT_DB
    eval_hooks_enabled: bool = False
    cors_origins: str = "*"
    ops_contact: str = "1800-123-4567"
    public_chat_base: str = ""  # e.g. https://ndr-console.vercel.app
    ops_token: str = ""  # when set, the ops console API (/api/ops, /api/metrics) requires it
    # Lets anyone open the console with one click ("Continue as reviewer") without knowing OPS_TOKEN.
    # Meant for a graded demo deploy; turn it off for a real pilot. Reviewer sessions are labelled in the audit trail.
    reviewer_access: bool = False

    # --- Telegram channel (optional): customers can continue the chat in Telegram ---
    telegram_bot: str = ""  # BotFather token; empty = Telegram off
    telegram_mode: str = "auto"  # auto (webhook if a public URL is known, else long polling) | webhook | polling | off
    telegram_webhook_base: str = ""  # public API URL for the webhook; Render's RENDER_EXTERNAL_URL is used when empty

    # --- Outreach hygiene: no proactive messages/calls at night (IST) ---
    quiet_hours_enabled: bool = True
    quiet_start_hour: int = 21
    quiet_end_hour: int = 9

    # --- Workers ---
    poller_enabled: bool = False
    poll_interval_s: int = 60
    poll_autostart_max: int = 150
    workers_enabled: bool = True
    reminder_after_s: int = 1800  # 30 min
    handoff_after_s: int = 1800  # another 30 min after the reminder
    voice_enabled: bool = True
    status_sync_enabled: bool = True  # re-read resolved shipments from the TMS, flag drift
    status_sync_interval_s: int = 300

    # --- LLM: NVIDIA NIM (Nemotron) only, OpenAI-compatible endpoint ---
    nvidia_api_key: str = Field("", validation_alias=AliasChoices("NVDIA_API", "NVIDIA_API_KEY", "NVIDIA_API"))
    nvidia_model: str = "nvidia/nemotron-3-ultra-550b-a55b"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_thinking: bool = True  # chat_template_kwargs.enable_thinking; reasoning is discarded, only the JSON answer is used
    llm_max_tokens: int = 1024  # room for the reasoning trace plus the short JSON answer
    llm_timeout_s: float = 15.0
    router_mode: str = "laya_gated"  # teacher_only | laya_gated | student_routed | shadow

    # --- Cost model (list-price equivalent, INR) ---
    llm_inr_per_1k_input: float = 0.009  # ~ USD 0.10 / 1M tokens
    llm_inr_per_1k_output: float = 0.035
    channel_inr_per_conversation: float = 0.12  # WhatsApp utility-template conversation
    usd_inr: float = 85.0

    # --- Testing ---
    fixed_now_ist: str = ""  # ISO datetime, freezes the clock (tests / eval harness)

    @field_validator("database_url")
    @classmethod
    def _blank_means_sqlite(cls, v: str) -> str:
        return v.strip() or DEFAULT_DB  # `DATABASE_URL=` in .env.example


@lru_cache
def get_settings() -> Settings:
    return Settings()
