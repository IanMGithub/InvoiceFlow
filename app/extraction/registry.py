from app.config import Settings
from app.extraction.base import ExtractionProvider
from app.extraction.rules import RulesProvider


def build_providers(settings: Settings) -> list[ExtractionProvider]:
    """Providers in the order to try them. Rules is always the last resort."""
    providers: list[ExtractionProvider] = [RulesProvider()]
    if settings.extraction_provider == "openai":
        from app.extraction.openai_provider import OpenAIProvider

        providers.insert(
            0,
            OpenAIProvider(
                settings.openai_api_key,
                settings.openai_model,
                settings.openai_timeout_seconds,
            ),
        )
    return providers
