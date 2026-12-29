"""答弁品質 (閣僚) の軸統合テスト (2026-12-28)。"""

from types import SimpleNamespace

from app.pipeline.speech_quality import (
    ANSWER_SYSTEM_PROMPT,
    SKIP_ROLE_CATEGORIES,
    SYSTEM_PROMPT,
    analysis_kind_for_role,
    system_prompt_for_kind,
)
from app.services.scoring import _compute_question_quality, _select_quality_source


def _member(role):
    return SimpleNamespace(id=1, role_category=role)


def _q(overall=60.0, count=20):
    return {
        "policy_relevance": overall,
        "constructiveness": overall,
        "expertise": overall,
        "national_interest": overall,
        "overall_quality": overall,
        "analyzed_count": count,
    }


class TestKindSelection:
    def test_cabinet_is_answer(self):
        assert analysis_kind_for_role("cabinet") == "answer"

    def test_others_are_question(self):
        assert analysis_kind_for_role("opposition_junior") == "question"
        assert analysis_kind_for_role(None) == "question"

    def test_chair_still_skipped_cabinet_not(self):
        assert "chair" in SKIP_ROLE_CATEGORIES
        assert "cabinet" not in SKIP_ROLE_CATEGORIES

    def test_prompts_differ_and_share_axes(self):
        assert system_prompt_for_kind("answer") is ANSWER_SYSTEM_PROMPT
        assert system_prompt_for_kind("question") is SYSTEM_PROMPT
        for key in ["policy_relevance", "constructiveness", "expertise", "national_interest"]:
            assert key in ANSWER_SYSTEM_PROMPT
        # 答弁ルーブリックの核: 逃げ減点・正面応答・財政観
        assert "はぐらかし" in ANSWER_SYSTEM_PROMPT
        assert "正面" in ANSWER_SYSTEM_PROMPT
        assert "社会保障支出の削減" in ANSWER_SYSTEM_PROMPT


class TestSourceSelection:
    def test_cabinet_prefers_answer(self):
        source, q = _select_quality_source(
            _member("cabinet"), {"question": _q(90), "answer": _q(40)}
        )
        assert source == "answer"
        assert q["overall_quality"] == 40

    def test_questioner_prefers_question(self):
        source, _ = _select_quality_source(
            _member("opposition_junior"), {"question": _q(90), "answer": _q(40)}
        )
        assert source == "question"

    def test_fallback_when_preferred_missing(self):
        source, _ = _select_quality_source(_member("cabinet"), {"question": _q(70)})
        assert source == "question"

    def test_legacy_flat_dict(self):
        source, q = _select_quality_source(_member("cabinet"), _q(55))
        assert source == "question"
        assert q["overall_quality"] == 55


class TestAxisComputation:
    def test_cabinet_axis_from_answer_scores(self):
        axis, raw, breakdown = _compute_question_quality(
            _member("cabinet"), {1: {"answer": _q(60, count=100)}}
        )
        assert axis is not None
        assert breakdown["source"] == "answer"
        assert breakdown["analyzed_speeches"] == 100
        assert breakdown["missing"] is False

    def test_low_answer_quality_scores_low(self):
        axis, _, _ = _compute_question_quality(
            _member("cabinet"), {1: {"answer": _q(30, count=100)}}
        )
        assert axis is not None and axis < 10

    def test_few_analyses_still_missing(self):
        axis, _, breakdown = _compute_question_quality(
            _member("cabinet"), {1: {"answer": _q(80, count=4)}}
        )
        assert axis is None
        assert breakdown["missing"] is True
        assert breakdown["source"] == "answer"

    def test_no_scores_missing(self):
        axis, _, breakdown = _compute_question_quality(_member("cabinet"), {})
        assert axis is None
        assert breakdown["source"] is None
