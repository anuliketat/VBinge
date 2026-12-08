import pytest
from pydantic import ValidationError

from vbinge.settings import AllTimeCfg, Ontology, SourceEntry, load_config


def test_repo_config_loads_and_validates():
    cfg = load_config()
    assert cfg.scoring.merge.k == 60
    assert set(cfg.scoring.providers.required) == set(cfg.providers_in.providers)
    assert cfg.ontology.version == cfg.scoring.experience.ontology_version


def test_only_reviewed_complete_sources_are_enabled():
    cfg = load_config()
    for name, s in cfg.sources.sources.items():
        if s.enabled:
            assert s.gate_complete and s.reviewed_by and s.reviewed_at, name


def test_only_tmdb_is_enabled_so_far():
    cfg = load_config()
    assert {n for n, s in cfg.sources.sources.items() if s.enabled} == {"tmdb"}


def test_tmdb_register_records_the_ai_prohibition():
    assert "PROHIBITED" in load_config().sources.sources["tmdb"].ai_processing_rights


def test_craft_features_not_assertable_from_text_scopes():
    cfg = load_config()
    for key, feat in cfg.ontology.features.items():
        if key.startswith("craft."):
            assert not {"SYNOPSIS_SCOPE", "PLOT_SUMMARY_SCOPE"} & set(feat.allowed_scopes), key


def test_weights_must_sum_to_one():
    with pytest.raises(ValidationError):
        AllTimeCfg(
            weights={"a": 0.5, "b": 0.4},
            motif_fit_weights={"a": 1.0},
            min_personal_fit=0.5,
            min_evidence=0.5,
            candidate_pool_size=10,
        )


def test_unknown_config_key_rejected():
    with pytest.raises(ValidationError):
        Ontology.model_validate({"version": "x", "features": {}, "bogus": 1})


def test_ontology_key_must_be_namespaced():
    with pytest.raises(ValidationError):
        Ontology.model_validate(
            {
                "version": "x",
                "features": {"oops.key": {"description": "d", "value_type": "bool", "allowed_scopes": []}},
            }
        )


def test_source_gate_complete_requires_reviewer():
    fields = {f: "x" for f in SourceEntry.model_fields if f not in ("enabled", "reviewed_by", "reviewed_at")}
    assert SourceEntry(**fields).gate_complete is False
    assert SourceEntry(**fields, reviewed_by="me", reviewed_at="2026-12-05").gate_complete is True
