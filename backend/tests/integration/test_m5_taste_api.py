import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from vbinge.api.routes_taste import get_gateway
from vbinge.llm_gateway.gateway import GatewayResult, ModelGateway
from vbinge.settings import get_config

from .test_m4_api import app4, get_h, mut_h  # noqa: F401

pytestmark = pytest.mark.integration


class Stub:
    """Stands in for ModelGateway: returns scripted outputs per capability."""

    maker = None

    def __init__(self, outputs):
        self.outputs, self.calls = outputs, []

    async def run(self, capability, prompt, output_model, **kw):
        self.calls.append((capability, prompt, kw))
        async with self.maker() as s:
            run_id = (
                await s.execute(
                    text(
                        "INSERT INTO ops.model_runs (capability, provider, model, input_hash, validation_status) "
                        "VALUES (:c,'stub','m','h','VALID') RETURNING id::text"
                    ),
                    {"c": capability},
                )
            ).scalar_one()
            await s.commit()
        return GatewayResult(
            output_model.model_validate(self.outputs[capability]), "stub", "m", run_id, False, False
        )


def extraction(label, quote, key="cognitive.puzzle_complexity", hypotheses=()):
    return {
        "user_stated": [{"statement": "liked it", "user_quote": quote}],
        "hypotheses": list(hypotheses),
        "motifs": [{"label": label, "importance": 0.8, "user_quote": quote, "features": [
            {"feature_key": key, "direction": "SEEK", "strength": 0.8, "confidence": 0.9, "explicit": True, "user_quote": quote}]}],
        "proposed_concepts": [],
    }  # fmt: skip


@pytest.fixture
async def app5(app4):  # noqa: F811
    c, maker, tid, sub = app4
    holder = {}

    def install(stub):
        stub.maker = maker
        holder["stub"] = stub
        c._transport.app.dependency_overrides[get_gateway] = lambda: stub  # type: ignore[attr-defined]
        return stub

    yield c, maker, tid, sub, install


def say(tid, text_, **kw):
    return {"title_id": tid, "scope": "WHOLE_TITLE", "text": text_, **kw}


async def profile(c, sub):
    return (await c.get("/api/v1/profile", headers=get_h(sub))).json()


async def test_scope_question_comes_first_and_uses_no_model(app5):
    c, _, tid, sub, install = app5
    stub = install(Stub({}))
    r = await c.post("/api/v1/profile/interactions", json={"title_id": tid}, headers=mut_h(sub))
    assert r.json()["step"] == "ASK_SCOPE" and "SEQUENCE" in r.json()["options"] and stub.calls == []


async def test_proposal_changes_nothing_until_confirmed_then_versions_are_immutable(app5):
    c, maker, tid, sub, install = app5
    quote = "the dream layers kept converging"
    install(Stub({"taste_extractor": extraction("Converging puzzle heists", quote)}))
    r = await c.post(
        "/api/v1/profile/interactions", json=say(tid, f"I loved how {quote} at the end."), headers=mut_h(sub)
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["step"] == "PROPOSAL" and body["proposal"]["motifs"][0]["label"] == "Converging puzzle heists"
    p = await profile(c, sub)
    assert p["profile_version"] == 0 and p["confirmed_motifs"] == [] and len(p["pending_proposals"]) == 1
    ok = await c.post(
        "/api/v1/profile/confirm",
        json={"proposal_id": body["proposal_id"], "action": "ACCEPT"},
        headers=mut_h(sub),
    )
    assert ok.json()["profile_version"] == 1
    p = await profile(c, sub)
    assert [m["state"] for m in p["confirmed_motifs"]] == ["CONFIRMED"] and p["pending_proposals"] == []

    # A second, unrelated taste stays a separate motif; version 1 is untouched.
    quote2 = "the ensemble set-pieces were pure fun"
    install(
        Stub({"taste_extractor": extraction("Ensemble action set-pieces", quote2, "affective.exhilaration")})
    )
    r2 = await c.post("/api/v1/profile/interactions", json=say(tid, f"{quote2}!"), headers=mut_h(sub))
    await c.post(
        "/api/v1/profile/confirm",
        json={"proposal_id": r2.json()["proposal_id"], "action": "ACCEPT"},
        headers=mut_h(sub),
    )
    p = await profile(c, sub)
    assert p["profile_version"] == 2 and {m["label"] for m in p["confirmed_motifs"]} == {
        "Converging puzzle heists",
        "Ensemble action set-pieces",
    }
    async with maker() as s:
        counts = (
            await s.execute(
                text(
                    "SELECT version, jsonb_array_length(snapshot->'motifs') FROM taste.profile_versions ORDER BY 1"
                )
            )
        ).all()
        assert [tuple(x) for x in counts] == [(1, 1), (2, 2)]
        with pytest.raises(DBAPIError):
            await s.execute(text("UPDATE taste.profile_versions SET reason='tamper'"))


async def test_rejecting_a_proposal_never_creates_a_version(app5):
    c, _, tid, sub, install = app5
    quote = "loved the twist"
    install(Stub({"taste_extractor": extraction("Twists", quote, "narrative.reversal")}))
    r = await c.post("/api/v1/profile/interactions", json=say(tid, quote), headers=mut_h(sub))
    rej = await c.post(
        "/api/v1/profile/confirm",
        json={"proposal_id": r.json()["proposal_id"], "action": "REJECT"},
        headers=mut_h(sub),
    )
    assert rej.json()["state"] == "REJECTED" and (await profile(c, sub))["profile_version"] == 0
    again = await c.post(
        "/api/v1/profile/confirm",
        json={"proposal_id": r.json()["proposal_id"], "action": "ACCEPT"},
        headers=mut_h(sub),
    )
    assert again.status_code == 409


async def test_ungrounded_model_claims_are_dropped_and_hypotheses_stay_uncertain(app5):
    c, _, tid, sub, install = app5
    quote = "slow and tense"
    hyp = {"statement": "probably dislikes gore", "user_quote": quote, "confidence": 0.3}
    out = extraction("Tension", quote, "affective.unease", [hyp])
    out["motifs"].append(
        {"label": "Hallucinated", "importance": 0.9, "user_quote": "never said", "features": []}
    )
    install(
        Stub({"taste_extractor": out, "question_phraser": {"question": "Is gore a dealbreaker for you?"}})
    )
    r = (
        await c.post("/api/v1/profile/interactions", json=say(tid, f"It was {quote}."), headers=mut_h(sub))
    ).json()
    assert [m["label"] for m in r["proposal"]["motifs"]] == ["Tension"]
    assert r["follow_up_question"] == "Is gore a dealbreaker for you?"
    p = await profile(c, sub)
    assert p["uncertain"][0]["statement"] == "probably dislikes gore" and p["confirmed_motifs"] == []


async def test_only_one_follow_up_per_interview(app5):
    c, maker, tid, sub, install = app5
    quote = "slow and tense"
    hyp = {"statement": "probably dislikes gore", "user_quote": quote, "confidence": 0.3}
    stub = install(
        Stub(
            {
                "taste_extractor": extraction("Tension", quote, "affective.unease", [hyp]),
                "question_phraser": {"question": "Is gore a dealbreaker?"},
            }
        )
    )
    first = (
        await c.post("/api/v1/profile/interactions", json=say(tid, f"It was {quote}."), headers=mut_h(sub))
    ).json()
    second = (
        await c.post(
            "/api/v1/profile/interactions",
            json=say(
                tid, f"It was {quote}.", answer="gore is fine", previous_proposal_id=first["proposal_id"]
            ),
            headers=mut_h(sub),
        )
    ).json()
    assert (
        second["follow_up_question"] is None
        and sum(1 for k, *_ in stub.calls if k == "question_phraser") == 1
    )
    async with maker() as s:
        states = (
            (await s.execute(text("SELECT state FROM taste.interview_proposals ORDER BY created_at")))
            .scalars()
            .all()
        )
    assert states == ["REJECTED", "PENDING"]  # the superseded proposal is closed


async def test_unconfigured_models_give_a_clear_error_and_change_nothing(app5):
    c, maker, tid, sub, _ = app5
    c._transport.app.dependency_overrides[get_gateway] = lambda: ModelGateway(maker, config=get_config())  # type: ignore[attr-defined]
    r = await c.post("/api/v1/profile/interactions", json=say(tid, "I liked it a lot"), headers=mut_h(sub))
    assert r.status_code == 503 and r.json()["error"]["code"] == "LLM_NOT_CONFIGURED"
    assert (await profile(c, sub))["pending_proposals"] == []


async def test_anchor_progress_counts_positive_and_contrast_titles(app5):
    c, _, tid, sub, _ = app5
    assert (await c.get("/api/v1/profile/anchors", headers=get_h(sub))).json()["anchors"] == []
    await c.post("/api/v1/feedback", json={"title_id": tid, "event_type": "LOVED"}, headers=mut_h(sub))
    a = (await c.get("/api/v1/profile/anchors", headers=get_h(sub))).json()
    assert (a["positives"], a["contrasts"], a["ready"]) == (1, 0, False)
    await c.post("/api/v1/feedback", json={"title_id": tid, "event_type": "NOT_FOR_ME"}, headers=mut_h(sub))
    a = (await c.get("/api/v1/profile/anchors", headers=get_h(sub))).json()
    assert (a["positives"], a["contrasts"]) == (0, 1)  # latest stance wins
