"""Every setting and key the API and ingestion need, in one place.

On a laptop the values come from the `.env` file in whofy-api. Render and GitHub
Actions pass them as environment variables, which win over the file.

A missing key does not stop the app from starting. Only the feature that needs
it stops working.
"""
import os
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

# Full path, so `.env` is found no matter which folder a command is run from.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = os.path.join(PROJECT_ROOT, ".env")


class Settings(BaseSettings):
    """Each field is filled from the variable with the same name in capitals:
    `database_url` comes from DATABASE_URL."""

    # Supabase Postgres (Session pooler connection string).
    database_url: Optional[str] = None

    # Websites allowed to call the API, separated by commas.
    cors_origins: str = "http://localhost:5173"

    # Groq runs the AI models for the chatbot and for reading resumes.
    groq_chatbot_api_key: Optional[str] = None
    groq_resume_parser_api_key: Optional[str] = None

    # Adzuna is a job source. Ingestion skips it when these are missing.
    adzuna_app_id: Optional[str] = None
    adzuna_app_key: Optional[str] = None

    # Supabase Auth. The JWKS URL and issuer are derived from the project URL.
    # supabase_jwt_secret is only needed as a fallback for projects that still
    # sign tokens with the legacy HS256 shared secret instead of asymmetric
    # (RS256/ES256) signing keys.
    supabase_url: Optional[str] = None
    supabase_jwt_secret: Optional[str] = None

    # Admin (service_role) key — server-only, never exposed to the frontend.
    # Required for account deletion (Supabase Admin API).
    supabase_service_role_key: Optional[str] = None

    # "ignore": other lines in `.env` are skipped instead of raising an error.
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    @property
    def supabase_jwks_url(self) -> Optional[str]:
        """Address of the public keys used to check that a login token is real."""
        if not self.supabase_url:
            return None
        return f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"

    @property
    def supabase_issuer(self) -> Optional[str]:
        """Who must have issued a login token: this Supabase project."""
        if not self.supabase_url:
            return None
        return f"{self.supabase_url.rstrip('/')}/auth/v1"


settings = Settings()
