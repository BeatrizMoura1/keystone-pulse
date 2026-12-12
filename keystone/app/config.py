from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

NO_ANSWER_TEXT = "No answer found."
ROLES = ("employee", "manager", "hr", "knowledge_admin")
ROLES_WITHOUT_RATING_TEXT = ("manager", "hr")


class Settings(BaseSettings):
    """Keystone service settings loaded from the environment and the local .env file.

    Settings are organised into the following groups:

    1. **LLM** - Gemini key/model, retry behaviour, chat history length.
    2. **Storage** - PostgreSQL connection strings and the folder of seed documents.
    3. **Service** - the key TeamPulse sends to call this service.
    """

    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="", alias="GEMINI_MODEL")
    llm_max_retries: int = Field(default=2, alias="LLM_MAX_RETRIES")
    llm_retry_wait_seconds: float = Field(default=3.0, alias="LLM_RETRY_WAIT_SECONDS")
    llm_transient_retries: int = Field(
        default=2,
        alias="LLM_TRANSIENT_RETRIES",
        description="Retries after a brief Gemini failure (HTTP 5xx or a refused or dropped connection).",
    )
    llm_transient_retry_wait_seconds: float = Field(
        default=2.0,
        alias="LLM_TRANSIENT_RETRY_WAIT_SECONDS",
        description="Seconds to wait before retrying a brief Gemini failure.",
    )
    chat_history_messages: int = Field(
        default=6,
        alias="CHAT_HISTORY_MESSAGES",
        description="How many earlier messages of the chat are sent with each question (0 disables follow-ups).",
    )

    docs_dir: str = Field(default="sample_documents", alias="DOCS_DIR")
    database_url: str = Field(
        default="postgresql://localhost/keystone_pulse",
        alias="DATABASE_URL",
        description="Shared TeamPulse PostgreSQL database (Neon in production, local PostgreSQL in development).",
    )
    test_database_url: str = Field(
        default="postgresql://localhost/keystone_pulse_test",
        alias="TEST_DATABASE_URL",
        description="Local PostgreSQL database the tests recreate; its data is wiped on every test.",
    )

    service_key: str = Field(
        default="",
        alias="KEYSTONE_SERVICE_KEY",
        description="Shared secret TeamPulse sends as a Bearer token; every call is refused while it is empty.",
    )

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
