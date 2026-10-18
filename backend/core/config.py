"""Environment-backed settings shared by backend infrastructure.

Feature-specific configuration remains close to its domain; this module owns
only settings needed by the application shell and database/auth infrastructure.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    require_auth: bool
    cors_origins: tuple[str, ...]

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.getenv(
                "DATABASE_URL",
                "postgresql://pokemon:pokemon@localhost:5432/pokemon_cards",
            ),
            require_auth=os.getenv("REQUIRE_AUTH", "true").lower() == "true",
            cors_origins=tuple(
                origin.strip()
                for origin in os.getenv("CORS_ORIGINS", "http://localhost:4200").split(
                    ","
                )
                if origin.strip()
            ),
        )


settings = Settings.from_env()
