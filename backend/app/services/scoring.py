"""スコアリングエンジン v2 (2026-12-28)

5軸スコア (立法活動/投票行動/政策影響力/透明性/質問・答弁品質) を
絶対尺度 (飽和型スケーリング) で算出する。比較群内パーセンタイルは廃止:
実績がほぼ無い軸はほぼ0点になり、短い発言の積み上げや
「比較群の大半が0」による水増しで高得点にはならない。

観点 (CLAUDE.md 参照): 国力・国民生活の向上と質疑時間の生産性を核に、
政府・与党の立法成果 (成立閣法) と閣法への賛成を上限付きで評価し、
パフォーマンス追及は質問品質の建設性・国益で減点し、閣僚は答弁品質
(正面応答・具体性) で同じ軸を評価する (2026-12-28)。
個人名・政党名による直接の順位操作はしない (行動ベースのみ)。
"""

import logging
import math
from collections import defaultdict

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.bill import Bill, BillSponsor
from app.models.member import Member
from app.models.political_fund import PoliticalFund
from app.models.score import MemberScore
from app.models.score_audit import ScoreAuditLog
from app.models.session import DietSession
from app.models.sleeping_detection import SleepingDetection
from app.models.speech import Speech
from app.models.speech_quality import SpeechQualityScore
from app.models.vote import VoteRecord, VoteResult
from app.models.weight_version import WeightVersion
from app.models.written_question import WrittenQuestion

logger = logging.getLogger(__name__)

SCORING_VERSION = "v2.0"

DEFAULT_WEIGHTS = {
    "legislative_activity": 0.30,
    "voting_behavior": 0.15,
    "policy_influence": 0.25,
    "transparency": 0.10,
    "question_quality": 0.20,
}

# 連立与党 (会期別)。成立閣法の成果配分に使う。
# 218回以前: 自公連立 / 219回以降 (2025年10月〜): 自民・維新連立
RULING_PARTIES = ("自由民主党", "日本維新の会")


def ruling_parties_for_session(session_number: int | None) -> tuple[str, ...]:
    if session_number is not None and session_number <= 218:
        return ("自由民主党", "公明党")
    return RULING_PARTIES

AXES = [
    "legislative_activity",
    "voting_behavior",
    "policy_influence",
    "transparency",
    "question_quality",
]


def _sat(x: float, k: float, cap: float) -> float:
    """飽和型スケーリング: x=0で0点、xが増えるほどcapに漸近する。"""
    if x <= 0:
        return 0.0
    return cap * (1 - math.exp(-x / k))


def _clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def quality_axis_from_subscores(
    policy_relevance: float,
    constructiveness: float,
    expertise: float,
    national_interest: float,
    analyzed_count: int,
) -> tuple[float | None, float]:
    """質問品質の絶対尺度化。

    建設性 (前提・責任範囲の正しさ、対案の有無) と国益を重くする再重み付け。
    分析数が少ない議員は50へ縮小し、軸は (値-40)*1.6 で中心化する
    (旧ルーブリックの平均67点がそのまま軸点になる水増しを防ぐ)。
    分析5件未満は欠測 (None) として総合から除外する。
    """
    reweighted = (
        0.20 * policy_relevance
        + 0.35 * constructiveness
        + 0.15 * expertise
        + 0.30 * national_interest
    )
    if analyzed_count < 5:
        return None, reweighted
    shrunk = 50 + (reweighted - 50) * analyzed_count / (analyzed_count + 15)
    return round(_clamp((shrunk - 40) * 1.6), 1), shrunk


def voting_axis(participation_rate: float, cabinet_aye_rate: float) -> float:
    """投票軸: 参加率と閣法賛成率を中心化して評価する。

    参加率90%・閣法賛成80%で50点。閣法への反対が多いほど下がり、
    全会一致に近い参加・賛成で80点前後になる (上限は式の性質上100)。
    投票記録が構造的に無い院 (衆議院) は呼び出し側で欠測扱いにする。
    """
    return round(_clamp(50 + (participation_rate - 90) * 2 + (cabinet_aye_rate - 80) * 0.5), 1)


def government_policy_points(
    party: str | None,
    role_category: str | None,
    enacted_cabinet_weighted: float,
    effective_speech: float,
    session_number: int | None = None,
) -> float:
    """成立閣法の成果配分 (政策影響力軸の内訳、上限付き)。

    閣僚 (与党所属のみ。旧政権の閣僚ロール残存を除く) は上限70、
    与党一般議員は上限35。個人の活動量 (実効発言量) で按分し、
    何もしていない議員が満額を受け取ることはない。
    """
    if enacted_cabinet_weighted <= 0 or not party:
        return 0.0
    ruling = ruling_parties_for_session(session_number)
    if role_category == "cabinet" and any(kw in party for kw in ruling):
        cap = 70.0
    elif any(kw in party for kw in ruling):
        cap = 35.0
    else:
        return 0.0
    activity_factor = 0.3 + 0.7 * (1 - math.exp(-effective_speech / 30)) if effective_speech > 0 else 0.3
    return round(_sat(enacted_cabinet_weighted, 12, cap) * activity_factor, 1)


SPEECH_DENSITY_BASELINE = 3000  # 基準文字数/回
DENSITY_CAP = 2.0
SLEEPING_PENALTY_PER_INCIDENT = 3.0  # 承認済み居眠り1件あたりのペナルティ（totalから減算）
SLEEPING_PENALTY_CAP = 15.0  # 居眠りペナルティ上限


def _get_active_weights(db: Session) -> tuple[dict, str | None]:
    """DBからアクティブな重みバージョンを取得する。

    Returns:
        (weights_dict, version_string) — DBにない場合は (DEFAULT_WEIGHTS, None)
    """
    active = (
        db.query(WeightVersion)
        .filter(WeightVersion.is_active.is_(True))
        .order_by(WeightVersion.created_at.desc())
        .first()
    )
    if not active:
        logger.info("No active weight version in DB, using DEFAULT_WEIGHTS")
        return DEFAULT_WEIGHTS, None
    if active.version == "v1.0":
        # v1 (パーセンタイル時代) の重みはv2絶対尺度では使わない
        logger.info("Legacy v1.0 weights in DB ignored, using v2 DEFAULT_WEIGHTS")
        return DEFAULT_WEIGHTS, SCORING_VERSION

    weights = {
        "legislative_activity": active.legislative_activity,
        "voting_behavior": active.voting_behavior,
        "policy_influence": active.policy_influence,
        "transparency": active.transparency,
        "question_quality": active.question_quality,
    }
    logger.info(f"Using weight version: {active.version}")
    return weights, active.version


def compute_scores_for_session(db: Session, session_number: int) -> int:
    """指定会期の全議員のスコアを算出する。"""
    diet_session = db.query(DietSession).filter_by(session_number=session_number).first()
    if not diet_session:
        logger.error(f"Session {session_number} not found")
        return 0

    # 会期内に活動実績（発言/投票/法案発議/質問主意書）のある議員のみ対象。
    # さらに政党情報のあるレコードに限る: 政党なしの大半は政府参考人・
    # 参考人・官僚であり、議員ランキングに混入していた (2026-12-28診断)。
    # 同一人物が衆参両方のレコードを持つ場合は活動量の多い方だけ残す。
    activity_counts = _get_active_member_ids(db, diet_session)
    if not activity_counts:
        logger.warning(f"No active members found for session {session_number}")
        return 0

    candidates = (
        db.query(Member)
        .filter(Member.id.in_(activity_counts.keys()), Member.party.isnot(None))
        .all()
    )
    by_name: dict[str, Member] = {}
    for member in candidates:
        current = by_name.get(member.name)
        if current is None or activity_counts[member.id] > activity_counts[current.id]:
            by_name[member.name] = member
    members = list(by_name.values())
    population_ids = {m.id for m in members}

    # 対象外 (活動なし・政党なし・重複レコード) の既存スコアを削除
    stale = (
        db.query(MemberScore)
        .filter(
            MemberScore.session_id == diet_session.id,
            MemberScore.member_id.notin_(population_ids),
        )
        .delete(synchronize_session=False)
    )
    if stale:
        logger.info(f"Deleted {stale} stale scores (out of population) for session {session_number}")

    logger.info(f"Computing scores for {len(members)} members in session {session_number}")

    # Phase 0: 重みバージョン取得
    weights, weights_version = _get_active_weights(db)

    # Phase 0.5: 質問品質の集約スコアを事前計算
    quality_scores = _compute_quality_scores_bulk(db, diet_session)

    # Phase 0.6: 居眠りペナルティ事前計算
    sleeping_penalties = _compute_sleeping_penalties_bulk(db, diet_session)

    # Phase 0.7: 政治資金データの一括取得
    fund_data = _compute_fund_data_bulk(db)

    # Phase 0.8: 成立閣法の重み合計 (政府成果配分の原資)
    enacted_cabinet_weighted = _enacted_cabinet_weighted(db, diet_session)

    # Phase 1: 絶対尺度の軸スコア算出 (欠測軸は None)
    raw_scores: dict[int, dict] = {}
    for member in members:
        raw_scores[member.id] = _compute_raw_scores(
            db, member, diet_session, quality_scores, fund_data, enacted_cabinet_weighted
        )

    # Phase 3: 総合スコア算出 + DB保存
    count = 0
    for member in members:
        mid = member.id
        result = raw_scores[mid]
        raw = result["raw"]
        norm = result["axes"]

        total = compute_total(norm, weights)

        # 居眠りペナルティ適用
        sleeping_info = sleeping_penalties.get(mid)
        if sleeping_info:
            penalty = sleeping_info["penalty"]
            total = max(0.0, round(total - penalty, 1))
            breakdown_sleeping = {
                "approved_incidents": sleeping_info["count"],
                "total_duration_sec": sleeping_info["total_duration"],
                "penalty_applied": penalty,
            }
        else:
            breakdown_sleeping = None

        grade = compute_grade(total)
        breakdown = result.get("breakdown", {})
        breakdown["scoring_version"] = SCORING_VERSION
        breakdown["weights"] = weights
        breakdown["missing_axes"] = [axis for axis in AXES if norm.get(axis) is None]
        if breakdown_sleeping:
            breakdown["sleeping_penalty"] = breakdown_sleeping

        # upsert
        existing = (
            db.query(MemberScore).filter_by(member_id=mid, session_id=diet_session.id).first()
        )

        # 監査ログ: before 値を記録
        audit = ScoreAuditLog(
            member_id=mid,
            session_number=session_number,
            prev_total=existing.total if existing else None,
            prev_grade=existing.grade if existing else None,
            prev_legislative_activity=existing.legislative_activity if existing else None,
            prev_voting_behavior=existing.voting_behavior if existing else None,
            prev_policy_influence=existing.policy_influence if existing else None,
            prev_transparency=existing.transparency if existing else None,
            prev_question_quality=existing.question_quality if existing else None,
            new_total=total,
            new_grade=grade,
            new_legislative_activity=norm["legislative_activity"] or 0.0,
            new_voting_behavior=norm["voting_behavior"] or 0.0,
            new_policy_influence=norm["policy_influence"] or 0.0,
            new_transparency=norm["transparency"] or 0.0,
            new_question_quality=norm["question_quality"] or 0.0,
            diff_total=round(total - existing.total, 1) if existing else 0.0,
            reason="scoring_v2_absolute",
            weights_version=weights_version,
        )
        db.add(audit)

        if existing:
            existing.legislative_activity_raw = raw["legislative_activity"]
            existing.voting_behavior_raw = raw["voting_behavior"]
            existing.policy_influence_raw = raw["policy_influence"]
            existing.transparency_raw = raw["transparency"]
            existing.question_quality_raw = raw["question_quality"]
            existing.legislative_activity = norm["legislative_activity"] or 0.0
            existing.voting_behavior = norm["voting_behavior"] or 0.0
            existing.policy_influence = norm["policy_influence"] or 0.0
            existing.transparency = norm["transparency"] or 0.0
            existing.question_quality = norm["question_quality"] or 0.0
            existing.total = total
            existing.grade = grade
            existing.breakdown = breakdown
        else:
            score = MemberScore(
                member_id=mid,
                session_id=diet_session.id,
                legislative_activity_raw=raw["legislative_activity"],
                voting_behavior_raw=raw["voting_behavior"],
                policy_influence_raw=raw["policy_influence"],
                transparency_raw=raw["transparency"],
                question_quality_raw=raw["question_quality"],
                legislative_activity=norm["legislative_activity"] or 0.0,
                voting_behavior=norm["voting_behavior"] or 0.0,
                policy_influence=norm["policy_influence"] or 0.0,
                transparency=norm["transparency"] or 0.0,
                question_quality=norm["question_quality"] or 0.0,
                total=total,
                grade=grade,
                breakdown=breakdown,
            )
            db.add(score)
        count += 1

    db.commit()
    logger.info(f"Computed scores for {count} members")
    return count


def _get_active_member_ids(db: Session, session: DietSession) -> dict[int, int]:
    """会期内に活動実績のある議員IDと活動件数を返す。

    活動実績 = 発言・投票・法案発議・質問主意書のいずれか。
    件数は同一人物の衆参重複レコードの代表選定に使う。
    """
    counts: dict[int, int] = defaultdict(int)

    for member_id, cnt in (
        db.query(Speech.member_id, func.count(Speech.id))
        .filter(Speech.session_id == session.id, Speech.member_id.isnot(None))
        .group_by(Speech.member_id)
        .all()
    ):
        counts[member_id] += cnt

    for member_id, cnt in (
        db.query(VoteRecord.member_id, func.count(VoteRecord.id))
        .join(VoteResult)
        .join(Bill)
        .filter(Bill.session_id == session.id)
        .group_by(VoteRecord.member_id)
        .all()
    ):
        counts[member_id] += cnt

    for member_id, cnt in (
        db.query(BillSponsor.member_id, func.count(BillSponsor.id))
        .join(Bill)
        .filter(Bill.session_id == session.id)
        .group_by(BillSponsor.member_id)
        .all()
    ):
        counts[member_id] += cnt

    for member_id, cnt in (
        db.query(WrittenQuestion.member_id, func.count(WrittenQuestion.id))
        .filter(WrittenQuestion.session_id == session.id, WrittenQuestion.member_id.isnot(None))
        .group_by(WrittenQuestion.member_id)
        .all()
    ):
        counts[member_id] += cnt

    counts.pop(None, None)
    return dict(counts)


def _enacted_cabinet_weighted(db: Session, session: DietSession) -> float:
    """会期内に成立した閣法の重み合計を返す。"""
    bills = (
        db.query(Bill)
        .filter(
            Bill.session_id == session.id,
            Bill.proposer_type == "cabinet",
            Bill.result.ilike("%成立%"),
        )
        .all()
    )
    return round(sum(_bill_kind_weight(b.title, b.bill_kind) for b in bills), 2)


def _compute_raw_scores(
    db: Session,
    member: Member,
    session: DietSession,
    quality_scores: dict | None = None,
    fund_data: dict[int, dict] | None = None,
    enacted_cabinet_weighted: float = 0.0,
) -> dict:
    """個別議員の軸スコア (絶対尺度、欠測はNone) とraw入力値を算出する。"""
    qq_axis, qq_raw, qq_breakdown = _compute_question_quality(member, quality_scores)
    las_axis, las_raw, las_breakdown = _compute_legislative_activity(
        db, member, session, qq_breakdown
    )
    vbs_axis, vbs_raw, vbs_breakdown = _compute_voting_behavior(db, member, session)
    pis_axis, pis_raw, pis_breakdown = _compute_policy_influence(
        db, member, session, enacted_cabinet_weighted, las_breakdown["effective_speech"]
    )
    ts_axis, ts_raw, ts_breakdown = _compute_transparency(db, member, session, fund_data)

    return {
        "axes": {
            "legislative_activity": las_axis,
            "voting_behavior": vbs_axis,
            "policy_influence": pis_axis,
            "transparency": ts_axis,
            "question_quality": qq_axis,
        },
        "raw": {
            "legislative_activity": las_raw,
            "voting_behavior": vbs_raw,
            "policy_influence": pis_raw,
            "transparency": ts_raw,
            "question_quality": qq_raw,
        },
        "breakdown": {
            "legislative_activity": las_breakdown,
            "voting_behavior": vbs_breakdown,
            "policy_influence": pis_breakdown,
            "transparency": ts_breakdown,
            "question_quality": qq_breakdown,
        },
    }


def _compute_legislative_activity(
    db: Session,
    member: Member,
    session: DietSession,
    quality_breakdown: dict | None = None,
) -> tuple[float, float, dict]:
    """立法活動スコア (LAS) 絶対尺度。

    法案発議 (上限30) + 質問品質で重み付けした実効発言 (上限55、
    閣僚・委員長は答弁が職務のため上限25) + 質問主意書 (上限8)。
    実効発言は1発言あたり1200字で頭打ちにし、短い発言の積み上げを抑える。
    """
    # 法案発議
    sponsorships = (
        db.query(BillSponsor)
        .join(Bill)
        .filter(
            BillSponsor.member_id == member.id,
            Bill.session_id == session.id,
        )
        .all()
    )

    bill_score = 0.0
    bills_sponsored = []
    for sp in sponsorships:
        bill = sp.bill
        co_count = (
            db.query(func.count(BillSponsor.id)).filter(BillSponsor.bill_id == bill.id).scalar()
        )
        weight = _sponsor_weight(sp.sponsor_type, co_count)
        score = weight
        bill_score += score

        bills_sponsored.append(
            {
                "bill_id": bill.id,
                "title": bill.title,
                "sponsor_type": sp.sponsor_type,
                "co_sponsors": co_count,
                "weight": weight,
                "score": round(score, 2),
            }
        )

    # 委員会質疑
    speeches = (
        db.query(Speech)
        .filter(
            Speech.member_id == member.id,
            Speech.session_id == session.id,
        )
        .all()
    )
    speech_count = len(speeches)
    total_chars = sum(s.speech_chars for s in speeches)
    avg_chars = total_chars / speech_count if speech_count > 0 else 0
    effective_speech = sum(min(s.speech_chars, 1200) for s in speeches) / 1500

    quality_value = (quality_breakdown or {}).get("reweighted_quality")
    if quality_value:
        quality_multiplier = (quality_value / 100) ** 2
    elif member.role_category in ("cabinet", "chair"):
        quality_multiplier = 0.35
    else:
        quality_multiplier = 0.5
    speech_cap = 25.0 if member.role_category in ("cabinet", "chair") else 55.0
    speech_points = _sat(effective_speech * quality_multiplier, 18, speech_cap)
    bill_points = _sat(bill_score, 2, 30)

    # 質問主意書
    wq_count = (
        db.query(func.count(WrittenQuestion.id))
        .filter(
            WrittenQuestion.member_id == member.id,
            WrittenQuestion.session_id == session.id,
        )
        .scalar()
    ) or 0
    wq_answered = (
        db.query(func.count(WrittenQuestion.id))
        .filter(
            WrittenQuestion.member_id == member.id,
            WrittenQuestion.session_id == session.id,
            WrittenQuestion.has_answer.is_(True),
        )
        .scalar()
    ) or 0
    wq_points = _sat(wq_count, 4, 8)

    axis = round(min(100.0, bill_points + speech_points + wq_points), 1)
    las_raw = round(bill_score + effective_speech * quality_multiplier, 2)

    breakdown = {
        "axis_score": axis,
        "bill_points": round(bill_points, 1),
        "bill_weight_sum": round(bill_score, 2),
        "speech_points": round(speech_points, 1),
        "effective_speech": round(effective_speech, 2),
        "quality_multiplier": round(quality_multiplier, 3),
        "written_questions_points": round(wq_points, 1),
        "bills_sponsored": bills_sponsored,
        "speech_count": speech_count,
        "total_speech_chars": total_chars,
        "avg_speech_chars": round(avg_chars, 0),
        "written_questions": wq_count,
        "written_questions_answered": wq_answered,
    }

    return axis, las_raw, breakdown


def _sponsor_weight(sponsor_type: str, co_count: int) -> float:
    """発議者タイプと共同発議者数に基づく重みを返す。"""
    if sponsor_type == "primary":
        return 1.0
    if co_count <= 5:
        return 0.5
    if co_count <= 20:
        return 0.3
    return 0.1


def _compute_voting_behavior(
    db: Session, member: Member, session: DietSession
) -> tuple[float | None, float, dict]:
    """投票行動スコア (VBS) 絶対尺度。

    参加率と閣法賛成率を中心化して評価する (voting_axis)。
    投票記録が構造的に無い院・会期は欠測 (None) とし、総合から除外する。
    """
    records = (
        db.query(VoteRecord, Bill)
        .join(VoteResult, VoteRecord.vote_result_id == VoteResult.id)
        .join(Bill, VoteResult.bill_id == Bill.id)
        .filter(
            VoteRecord.member_id == member.id,
            Bill.session_id == session.id,
        )
        .all()
    )

    vote_opportunities = (
        db.query(func.count(VoteResult.id))
        .join(Bill)
        .filter(
            Bill.session_id == session.id,
            VoteResult.chamber == member.chamber,
        )
        .scalar()
    ) or 0

    if vote_opportunities == 0:
        return None, 0.0, {
            "missing": True,
            "reason": "no_vote_records_for_chamber",
            "votes_cast": 0,
            "vote_opportunities": 0,
            "participation_rate": 0.0,
        }

    votes = [r.vote for r, _ in records]
    votes_cast = sum(1 for v in votes if v != "absent")
    participation_rate = votes_cast / vote_opportunities * 100
    aye_count = votes.count("aye")
    nay_count = votes.count("nay")
    abstain_count = votes.count("abstain")
    absent_count = votes.count("absent")

    cabinet_aye = sum(1 for r, b in records if b.proposer_type == "cabinet" and r.vote == "aye")
    cabinet_nay = sum(1 for r, b in records if b.proposer_type == "cabinet" and r.vote == "nay")
    cabinet_aye_rate = (
        cabinet_aye / (cabinet_aye + cabinet_nay) * 100
        if (cabinet_aye + cabinet_nay) > 0
        else 80.0
    )

    axis = voting_axis(participation_rate, cabinet_aye_rate)
    breakdown = {
        "axis_score": axis,
        "votes_cast": votes_cast,
        "vote_opportunities": vote_opportunities,
        "participation_rate": round(participation_rate, 1),
        "cabinet_aye": cabinet_aye,
        "cabinet_nay": cabinet_nay,
        "cabinet_aye_rate": round(cabinet_aye_rate, 1),
        "absent_count": absent_count,
        "abstain_count": abstain_count,
        "aye_count": aye_count,
        "nay_count": nay_count,
    }
    return axis, round(participation_rate, 1), breakdown


def _compute_policy_influence(
    db: Session,
    member: Member,
    session: DietSession,
    enacted_cabinet_weighted: float = 0.0,
    effective_speech: float = 0.0,
) -> tuple[float, float, dict]:
    """政策影響力スコア (PIS) 絶対尺度。

    本人発議の成立法案 (上限70) + 答弁付き質問主意書 (上限20、量産抑制)
    + 成立閣法の政府成果配分 (閣僚上限70/与党一般上限35、活動量按分)。
    """
    enacted_sponsorships = (
        db.query(BillSponsor)
        .join(Bill)
        .filter(
            BillSponsor.member_id == member.id,
            Bill.session_id == session.id,
            Bill.result.ilike("%成立%"),
        )
        .all()
    )

    enacted_weight = 0.0
    enacted_bills = []
    for sp in enacted_sponsorships:
        bill = sp.bill
        kind_weight = _bill_kind_weight(bill.title, bill.bill_kind)
        enacted_weight += kind_weight
        enacted_bills.append(
            {"bill_id": bill.id, "title": bill.title, "kind_weight": kind_weight}
        )
    enacted_points = _sat(enacted_weight, 1.5, 70)

    wq_answered_count = (
        db.query(func.count(WrittenQuestion.id))
        .filter(
            WrittenQuestion.member_id == member.id,
            WrittenQuestion.session_id == session.id,
            WrittenQuestion.has_answer.is_(True),
        )
        .scalar()
    ) or 0
    wq_points = _sat(wq_answered_count, 8, 20)

    gov_points = government_policy_points(
        member.party,
        member.role_category,
        enacted_cabinet_weighted,
        effective_speech,
        session.session_number,
    )

    axis = round(min(100.0, enacted_points + wq_points + gov_points), 1)
    pis_raw = round(enacted_weight + wq_answered_count * 0.3, 2)
    breakdown = {
        "axis_score": axis,
        "enacted_bills": enacted_bills,
        "enacted_points": round(enacted_points, 1),
        "enacted_weight": round(enacted_weight, 2),
        "enacted_count": len(enacted_bills),
        "written_questions_answered": wq_answered_count,
        "written_questions_points": round(wq_points, 1),
        "government_points": gov_points,
        "enacted_cabinet_weighted": enacted_cabinet_weighted,
    }
    return axis, pis_raw, breakdown


def _bill_kind_weight(title: str, bill_kind: str) -> float:
    """法案の種類に基づく重みを返す。

    閣法は重要度高（1.0）、衆法/参法は 0.8。
    改正法案は種類に応じて減額。
    """
    title_str = title or ""
    kind = bill_kind or ""

    # 法案種別による基本ウェイト
    if kind == "閣法":
        base = 1.0
    else:
        # 衆法 / 参法 / その他
        base = 0.8

    # 改正法案の場合は減額
    if "改正" not in title_str:
        return base  # 新規立法
    if any(kw in title_str for kw in ["一部改正", "軽微", "整備"]):
        return base * 0.3  # 軽微改正
    return base * 0.7  # 大規模改正


FUND_TRANSPARENCY_WEIGHT = 0.3  # 政治資金データの透明性への寄与率


def _compute_transparency(
    db: Session,
    member: Member,
    session: DietSession,
    fund_data: dict[int, dict] | None = None,
) -> tuple[float, float, dict]:
    """透明性スコア (TS) - 多様な委員会への参加率 + 政治資金の透明性

    1. 活動多様性: 発言した会議の種類の広さ（0-100）
    2. 資金透明性: 政治資金の個人献金比率・使途明確性（0-100）

    最終スコア = 活動多様性 × (1 - fund_weight) + 資金透明性 × fund_weight
    """
    # 活動多様性: この議員が発言した会議のユニーク数
    member_meetings = (
        db.query(func.count(func.distinct(Speech.meeting_name)))
        .filter(
            Speech.member_id == member.id,
            Speech.session_id == session.id,
        )
        .scalar()
    ) or 0

    total_meetings = (
        db.query(func.count(func.distinct(Speech.meeting_name)))
        .filter(Speech.session_id == session.id)
        .scalar()
    ) or 1

    diversity_rate = member_meetings / total_meetings * 100

    # 資金透明性
    fund_score = 0.0
    fund_breakdown = {}

    if fund_data and member.id in fund_data:
        fi = fund_data[member.id]
        fund_score = fi["transparency_score"]
        fund_breakdown = {
            "total_income": fi["total_income"],
            "individual_ratio": fi["individual_ratio"],
            "corporate_ratio": fi["corporate_ratio"],
            "fundraising_ratio": fi["fundraising_ratio"],
            "research_ratio": fi["research_ratio"],
            "fund_transparency_score": round(fund_score, 1),
        }

    # 絶対尺度: 参加会議の多様性 (上限60) + 政治資金透明性 (上限40)
    meeting_points = _sat(member_meetings, 5, 60)
    fund_points = fund_score * 0.4 if (fund_data and member.id in fund_data) else 0.0
    axis = round(min(100.0, meeting_points + fund_points), 1)

    breakdown = {
        "axis_score": axis,
        "meeting_points": round(meeting_points, 1),
        "fund_points": round(fund_points, 1),
        "member_meetings": member_meetings,
        "total_meetings": total_meetings,
        "diversity_rate": round(diversity_rate, 1),
        **fund_breakdown,
    }

    return axis, float(member_meetings), breakdown


def _compute_sleeping_penalties_bulk(db: Session, session: DietSession) -> dict[int, dict]:
    """会期内の承認済み居眠り検出からペナルティを一括計算する。

    Returns:
        {member_id: {"count": int, "total_duration": float, "penalty": float}}
    """
    try:
        results = (
            db.query(
                SleepingDetection.member_id,
                func.count(SleepingDetection.id).label("incident_count"),
                func.sum(SleepingDetection.duration_sec).label("total_duration"),
            )
            .filter(
                SleepingDetection.session_id == session.id,
                SleepingDetection.review_status == "approved",
                SleepingDetection.member_id.isnot(None),
            )
            .group_by(SleepingDetection.member_id)
            .all()
        )
        penalties = {}
        for row in results:
            raw_penalty = row.incident_count * SLEEPING_PENALTY_PER_INCIDENT
            penalty = min(raw_penalty, SLEEPING_PENALTY_CAP)
            penalties[row.member_id] = {
                "count": int(row.incident_count),
                "total_duration": float(row.total_duration),
                "penalty": round(penalty, 1),
            }
        return penalties
    except Exception:
        db.rollback()
        logger.info("sleeping_detections table not available, skipping sleeping penalties")
        return {}


def _compute_quality_scores_bulk(db: Session, session: DietSession) -> dict[int, dict]:
    """会期内の質問・答弁品質サブスコア平均を種別ごとに一括取得する。

    戻り値: {member_id: {"question": {...}, "answer": {...}}}
    閣僚は answer、それ以外は question を軸に使う (2026-12-28)。
    """
    try:
        results = (
            db.query(
                SpeechQualityScore.member_id,
                SpeechQualityScore.analysis_kind,
                func.avg(SpeechQualityScore.policy_relevance).label("policy_relevance"),
                func.avg(SpeechQualityScore.constructiveness).label("constructiveness"),
                func.avg(SpeechQualityScore.expertise).label("expertise"),
                func.avg(SpeechQualityScore.national_interest).label("national_interest"),
                func.avg(SpeechQualityScore.overall_quality).label("overall_quality"),
                func.count(SpeechQualityScore.id).label("analyzed_count"),
            )
            .filter(SpeechQualityScore.session_id == session.id)
            .group_by(SpeechQualityScore.member_id, SpeechQualityScore.analysis_kind)
            .all()
        )
        out: dict[int, dict] = {}
        for row in results:
            kind = row.analysis_kind or "question"
            out.setdefault(row.member_id, {})[kind] = {
                "policy_relevance": float(row.policy_relevance or 0),
                "constructiveness": float(row.constructiveness or 0),
                "expertise": float(row.expertise or 0),
                "national_interest": float(row.national_interest or 0),
                "overall_quality": float(row.overall_quality or 0),
                "analyzed_count": int(row.analyzed_count),
            }
        return out
    except Exception:
        db.rollback()
        logger.info("speech_quality_scores table not available, skipping quality scores")
        return {}


def _compute_fund_data_bulk(db: Session) -> dict[int, dict]:
    """全議員の政治資金データを一括取得し、透明性スコアを計算する。

    透明性スコアの評価基準:
    - 個人献金比率が高い → 透明性が高い（市民からの支持）
    - 企業献金・パーティー券依存度が低い → 透明性が高い
    - 調査研究費比率が高い → 政策立案に投資している
    - 収支報告書が存在する → 基本的な透明性

    Returns:
        {member_id: {"transparency_score": float, ...}}
    """
    try:
        # 最新年度のデータを取得（議員ごとに団体を合算）
        funds = db.query(PoliticalFund).all()
        if not funds:
            return {}

        # 議員ごとに最新年度の合算
        member_funds: dict[int, dict] = {}
        for f in funds:
            mid = f.member_id
            if mid not in member_funds:
                member_funds[mid] = {
                    "latest_year": f.report_year,
                    "total_income": 0.0,
                    "individual_donations": 0.0,
                    "corporate_donations": 0.0,
                    "fundraising_party": 0.0,
                    "total_expenditure": 0.0,
                    "research_expenses": 0.0,
                    "political_activity": 0.0,
                }
            info = member_funds[mid]
            # 同一年度または最新年度のデータを合算
            if f.report_year >= info["latest_year"]:
                if f.report_year > info["latest_year"]:
                    # より新しい年度が見つかった場合はリセット
                    info["latest_year"] = f.report_year
                    for key in list(info.keys()):
                        if key != "latest_year":
                            info[key] = 0.0
                info["total_income"] += f.total_income
                info["individual_donations"] += f.individual_donations
                info["corporate_donations"] += f.corporate_donations
                info["fundraising_party"] += f.fundraising_party
                info["total_expenditure"] += f.total_expenditure
                info["research_expenses"] += f.research_expenses
                info["political_activity"] += f.political_activity

        result: dict[int, dict] = {}
        for mid, info in member_funds.items():
            income = info["total_income"]
            if income <= 0:
                # 収入0の場合、報告書が存在するだけで基本点
                result[mid] = {
                    "transparency_score": 30.0,
                    "total_income": 0.0,
                    "individual_ratio": 0.0,
                    "corporate_ratio": 0.0,
                    "fundraising_ratio": 0.0,
                    "research_ratio": 0.0,
                }
                continue

            individual_ratio = info["individual_donations"] / income
            corporate_ratio = info["corporate_donations"] / income
            fundraising_ratio = info["fundraising_party"] / income

            expenditure = info["total_expenditure"]
            research_ratio = info["research_expenses"] / expenditure if expenditure > 0 else 0.0

            # 透明性スコア計算 (0-100)
            # 1. 基本点: 報告書が存在する = 30点
            score = 30.0
            # 2. 個人献金比率ボーナス (最大20点)
            score += min(individual_ratio * 100, 20.0)
            # 3. 企業献金・パーティー券低依存ボーナス (最大25点)
            dependency = corporate_ratio + fundraising_ratio
            score += max(0, 25.0 - dependency * 50)
            # 4. 調査研究費比率ボーナス (最大15点)
            score += min(research_ratio * 100, 15.0)
            # 5. 収支バランス（支出が収入の範囲内）(最大10点)
            if expenditure <= income * 1.1:
                score += 10.0
            elif expenditure <= income * 1.5:
                score += 5.0

            score = min(score, 100.0)

            result[mid] = {
                "transparency_score": round(score, 1),
                "total_income": income,
                "individual_ratio": round(individual_ratio, 3),
                "corporate_ratio": round(corporate_ratio, 3),
                "fundraising_ratio": round(fundraising_ratio, 3),
                "research_ratio": round(research_ratio, 3),
            }
        return result
    except Exception:
        db.rollback()
        logger.info("political_funds table not available, skipping fund data")
        return {}


def _select_quality_source(member: Member, by_kind: dict) -> tuple[str | None, dict | None]:
    """議員の役割に応じて使う品質スコア種別を選ぶ。

    閣僚は答弁品質 (answer) を優先し、なければ質問品質にフォールバック。
    それ以外は質問品質を優先し、なければ答弁品質を使う。
    旧形式 (種別なしの平坦な dict) も受け付ける。
    """
    if not by_kind:
        return None, None
    if "analyzed_count" in by_kind:  # 旧形式
        return "question", by_kind
    preferred = "answer" if member.role_category == "cabinet" else "question"
    fallback = "question" if preferred == "answer" else "answer"
    if preferred in by_kind:
        return preferred, by_kind[preferred]
    if fallback in by_kind:
        return fallback, by_kind[fallback]
    return None, None


def _compute_question_quality(
    member: Member,
    quality_scores: dict | None = None,
) -> tuple[float | None, float, dict]:
    """質問・答弁品質スコア (QQS) 絶対尺度。

    質問者は質問品質、閣僚は答弁品質のサブスコアを建設性・国益重視で
    再重み付けする。分析5件未満は欠測 (None)。
    """
    if not quality_scores or member.id not in quality_scores:
        return None, 0.0, {
            "missing": True,
            "source": None,
            "avg_quality": 0.0,
            "analyzed_speeches": 0,
        }

    source, q = _select_quality_source(member, quality_scores[member.id])
    if q is None:
        return None, 0.0, {
            "missing": True,
            "source": None,
            "avg_quality": 0.0,
            "analyzed_speeches": 0,
        }
    axis, reweighted = quality_axis_from_subscores(
        q["policy_relevance"],
        q["constructiveness"],
        q["expertise"],
        q["national_interest"],
        q["analyzed_count"],
    )
    breakdown = {
        "axis_score": axis,
        "missing": axis is None,
        "source": source,
        "avg_quality": round(q["overall_quality"], 1),
        "reweighted_quality": round(reweighted, 1),
        "policy_relevance": round(q["policy_relevance"], 1),
        "constructiveness": round(q["constructiveness"], 1),
        "expertise": round(q["expertise"], 1),
        "national_interest": round(q["national_interest"], 1),
        "analyzed_speeches": q["analyzed_count"],
    }
    return axis, round(reweighted, 1), breakdown


def _normalize_group(
    raw_scores: dict[int, dict],
    member_ids: list[int],
    normalized_scores: dict[int, dict],
):
    """[廃止・互換用] 比較群内でパーセンタイルランク正規化する。v2では未使用。

    同点の議員には平均ランク方式で同一パーセンタイルを付与。
    最高値は100に到達する（rank / (n-1) * 100）。
    """
    axes = [
        "legislative_activity",
        "voting_behavior",
        "policy_influence",
        "transparency",
        "question_quality",
    ]

    for axis in axes:
        values = [(mid, raw_scores[mid][axis]) for mid in member_ids if mid in raw_scores]
        if not values:
            continue

        sorted_values = sorted(values, key=lambda x: x[1])
        n = len(sorted_values)

        if n == 1:
            mid = sorted_values[0][0]
            if mid not in normalized_scores:
                normalized_scores[mid] = {}
            normalized_scores[mid][axis] = 50.0
            continue

        # 同点グループに平均ランクを付与
        rank_map: dict[int, float] = {}
        i = 0
        while i < n:
            j = i
            # 同じスコアの範囲を探す
            while j < n and sorted_values[j][1] == sorted_values[i][1]:
                j += 1
            # i..j-1 が同点グループ。平均ランクを計算
            avg_rank = sum(range(i, j)) / (j - i)
            for k in range(i, j):
                mid = sorted_values[k][0]
                rank_map[mid] = avg_rank
            i = j

        for mid, avg_rank in rank_map.items():
            if mid not in normalized_scores:
                normalized_scores[mid] = {}
            percentile = (avg_rank / (n - 1)) * 100
            normalized_scores[mid][axis] = round(percentile, 1)


def compute_total(normalized: dict, weights: dict | None = None) -> float:
    """軸スコアから総合スコアを算出する。欠測軸 (None/欠落) は除外して再正規化する。"""
    w = weights or DEFAULT_WEIGHTS
    total = 0.0
    weight_sum = 0.0
    for axis in AXES:
        value = normalized.get(axis)
        if value is None:
            continue
        total += value * w[axis]
        weight_sum += w[axis]
    if weight_sum == 0:
        return 0.0
    return round(total / weight_sum, 1)


def compute_grade(total: float) -> str:
    """総合スコアからグレードを判定する (絶対尺度v2の分布に合わせた閾値)。"""
    if total >= 35:
        return "A"
    if total >= 28:
        return "B"
    if total >= 20:
        return "C"
    if total >= 12:
        return "D"
    return "F"
