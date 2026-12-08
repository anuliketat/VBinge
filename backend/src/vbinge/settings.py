"""Application settings: environment (.env) plus validated YAML configs in /config."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO_ROOT / "config"


class Env(BaseSettings):
    """Secrets and deployment values. Never committed; see .env.example."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    database_url: str | None = None
    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    supabase_jwt_secret: str | None = None
    supabase_service_role_key: str | None = None
    auth_allowed_emails: str = ""
    app_origin: str = "http://localhost:3000"
    tmdb_api_read_token: str | None = None
    wikimedia_contact: str | None = None
    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    openrouter_api_key: str | None = None
    ollama_base_url: str | None = None
    youtube_api_key: str | None = None

    @property
    def allowed_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.auth_allowed_emails.split(",") if e.strip()}


# ---- YAML config models (strict: unknown keys fail fast) -------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AvailabilityCfg(_Strict):
    hot_refresh_hours: int = Field(gt=0)
    warm_refresh_hours: int = Field(gt=0)
    stale_after_hours: int = Field(gt=0)
    included_access_types: list[str]


class AllTimeCfg(_Strict):
    weights: dict[str, float]
    motif_fit_weights: dict[str, float]
    min_personal_fit: float = Field(ge=0, le=1)
    min_evidence: float = Field(ge=0, le=1)
    candidate_pool_size: int = Field(gt=0)

    @model_validator(mode="after")
    def _weights_sum(self) -> AllTimeCfg:
        for name, w in (("weights", self.weights), ("motif_fit_weights", self.motif_fit_weights)):
            if abs(sum(w.values()) - 1.0) > 1e-9:
                raise ValueError(f"all_time.{name} must sum to 1.0")
        return self


class CurrentCfg(_Strict):
    weights: dict[str, float]
    min_quality: float = Field(ge=0, le=1)
    min_evidence: float = Field(ge=0, le=1)
    min_buzz_for_momentum_route: float = Field(ge=0, le=1)
    new_to_ott_window_days: int = Field(gt=0)
    newly_released_window_days: int = Field(gt=0)
    min_independent_source_families: int = Field(ge=1)

    @model_validator(mode="after")
    def _weights_sum(self) -> CurrentCfg:
        if abs(sum(self.weights.values()) - 1.0) > 1e-9:
            raise ValueError("current.weights must sum to 1.0")
        return self


class MergeCfg(_Strict):
    method: Literal["weighted_rrf"]
    k: int = Field(gt=0)
    all_time_weight: float = Field(ge=0, le=1)
    current_weight: float = Field(ge=0, le=1)
    exploration_every_n: int = Field(gt=0)
    max_per_franchise_in_top10: int = Field(gt=0)


class ExperienceCfg(_Strict):
    ontology_version: str
    require_evidence_for_observed_claims: bool
    allow_trailer_scope_claims: bool
    allow_unlicensed_media_ingestion: bool


class ProvidersCfg(_Strict):
    required: list[str]


class ScoringConfig(_Strict):
    version: str
    region: str
    providers: ProvidersCfg
    availability: AvailabilityCfg
    all_time: AllTimeCfg
    current: CurrentCfg
    merge: MergeCfg
    experience: ExperienceCfg
    unknown_policy: Literal["renormalize_and_penalize_confidence"]


class OntologyFeature(_Strict):
    description: str
    value_type: Literal["intensity", "bool", "categorical"]
    allowed_scopes: list[str]


class Ontology(_Strict):
    version: str
    features: dict[str, OntologyFeature]

    @model_validator(mode="after")
    def _namespaced(self) -> Ontology:
        ns = {"affective", "cognitive", "narrative", "craft", "relational", "context"}
        for key in self.features:
            if key.split(".", 1)[0] not in ns:
                raise ValueError(f"ontology key {key!r} must start with one of {sorted(ns)}")
        return self


class SourceEntry(_Strict):
    """Every field of the spec's section 4 source gate. Adapters refuse incomplete entries."""

    provider: str
    dataset_or_api: str
    permitted_purpose: str
    commercial_status: str
    attribution_text: str
    cache_retention_rule: str
    derivative_data_rights: str
    ai_processing_rights: str
    deletion_obligations: str
    rate_limits: str
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    enabled: bool = False

    @property
    def gate_complete(self) -> bool:
        for f in type(self).model_fields:
            if f == "enabled":
                continue
            v = getattr(self, f)
            if v is None or str(v).strip() == "" or str(v).startswith("TODO"):
                return False
        return True


class SourcesConfig(_Strict):
    sources: dict[str, SourceEntry]


class ProviderCfg(_Strict):
    base_url: str | None = None
    api_key_env: str | None = None
    daily_request_budget: int | None = Field(default=None, gt=0)
    private_notes_ok: bool = False


class CapabilityCfg(_Strict):
    chain: list[str] = []  # "provider:model"
    temperature: float = Field(default=0, ge=0, le=2)
    max_tokens: int | None = Field(default=None, gt=0)
    timeout_s: float | None = Field(default=None, gt=0)
    enabled: bool = True
    reserved_interactive_budget: int | None = Field(default=None, ge=0)


class ModelsConfig(_Strict):
    providers: dict[str, ProviderCfg] = {}
    capabilities: dict[str, CapabilityCfg] = {}
    embeddings: dict[str, Any] = {}

    @model_validator(mode="after")
    def _chains_reference_known_providers(self) -> ModelsConfig:
        for name, cap in self.capabilities.items():
            for entry in cap.chain:
                provider, _, model = entry.partition(":")
                if provider not in self.providers or not model:
                    raise ValueError(f"capability {name!r}: bad chain entry {entry!r}")
        return self


class ProvidersIn(_Strict):
    region: str
    providers: dict[str, list[str]]  # canonical key -> alias list (must resolve to exactly one vendor id)
    variants: dict[str, list[str]] = {}  # canonical key -> exact names of extra listings of the same service


class Config(_Strict):
    scoring: ScoringConfig
    ontology: Ontology
    sources: SourcesConfig
    models: ModelsConfig
    providers_in: ProvidersIn


def _load(name: str) -> Any:
    with (CONFIG_DIR / name).open() as f:
        return yaml.safe_load(f)


def load_config(config_dir: Path | None = None) -> Config:
    global CONFIG_DIR
    if config_dir is not None:
        CONFIG_DIR = config_dir
    return Config(
        scoring=ScoringConfig.model_validate(_load("scoring.v1.yaml")),
        ontology=Ontology.model_validate(_load("ontology.v0.1.yaml")),
        sources=SourcesConfig.model_validate(_load("sources.yaml")),
        models=ModelsConfig.model_validate(_load("models.yaml")),
        providers_in=ProvidersIn.model_validate(_load("providers.in.yaml")),
    )


@lru_cache
def get_env() -> Env:
    return Env()


@lru_cache
def get_config() -> Config:
    return load_config()
