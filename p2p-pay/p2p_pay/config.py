from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_key: str = ""
    admin_password: str = ""
    encryption_key: str = ""
    sms_secret: str = ""
    webhook_url: str = ""
    webhook_secret: str = ""
    database_url: str = "sqlite+aiosqlite:///./data/p2p.db"
    card_number: str = ""
    card_holder: str = ""
    topup_min: int = 1000
    topup_max: int = 20_000_000
    topup_ttl_minutes: int = 10
    late_match_hours: int = 24
    review_after_minutes: int = 15
    notify_bot_token: str = ""
    notify_chat_id: str = ""
    tg_api_id: str = ""
    tg_api_hash: str = ""
    public_url: str = ""  # admin panelda SMS manzili to'g'ri ko'rinishi uchun (https://pay.example.uz)


settings = Settings()
