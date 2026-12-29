"""質問品質分析パイプライン

国会発言をLLMで分析し、質問の品質をスコアリングする。
2026-12-28決定: 中立ではなく、CLAUDE.mdの観点（国力・国民生活の向上、
質疑時間の生産性、財政観、前提・責任範囲の正しさ）を明示して評価する。

バックエンド:
  - デフォルト: Ollama (ローカル、コスト無料)
  - 代替: Anthropic Claude API (SPEECH_QUALITY_BACKEND=anthropic)

使用例:
  python -m app.pipeline.runner --pipeline speech_quality --session 213
"""

import json
import logging
import os
import re
import time

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session as DBSession

from app.models.member import Member
from app.models.session import DietSession
from app.models.speech import Speech
from app.models.speech_quality import SpeechQualityScore

logger = logging.getLogger(__name__)

# バッチ設定
BATCH_SIZE = 20
MAX_RETRIES = 3
RETRY_BASE_DELAY = 2.0
MAX_SPEECH_CHARS = 4000
MIN_SPEECH_CHARS = 200  # 200字未満の短い発言はスキップ
PARALLEL_WORKERS = int(os.environ.get("SPEECH_QUALITY_WORKERS", "4"))

# フィルタリング対象外のrole_category（議長・委員長は手続き役のため欠測維持）
# 閣僚 (cabinet) は答弁品質ルーブリックで分析する (2026-12-28)。
# 欠測のまま総合から除外すると、質疑側だけが厳しく評価される分だけ
# 閣僚が相対的に有利になるため、答弁側にも同じ軸で評価可能な形を作る。
SKIP_ROLE_CATEGORIES = {"chair"}
ANSWER_ROLE_CATEGORIES = {"cabinet"}

# LLMバックエンド設定
LLM_BACKEND = os.environ.get("SPEECH_QUALITY_BACKEND", "ollama")  # "ollama" or "anthropic"
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "gemma4:12b")

SYSTEM_PROMPT = """\
あなたは国会質疑の品質を評価する分析システムです。GiinScoreは中立ではなく、以下の観点を明示して評価します。

## 前提思想・観点
国会の質疑時間は有限の国家資源である。この時間は国力の向上と国民生活の改善に直結する政策議論に使われるべきである。
- 与党側を概ね支持する立場を取る。ただし政府・与党への批判でも、前提が正確で責任範囲が正しく、具体的な改善提案を伴うものは高評価とする。
- 厳しく追及する側が正しいとは扱わない。質問の前提（事実関係）と責任範囲（答えるべき立場の相手か）を点検し、前提が誤っている・責任の向け先が違う追及は、声が大きくても低評価とする。
- 野党のパフォーマンス政治（見せ場作り、メディア向けの言い回し、実質を伴わない追及）は低評価とする。
- 財政観: 若年層→高齢層への移転構造の是正、社会保障支出の削減を優先する。消費税減税を支持し、所得制限付き支援金には懐疑的である。この方向の提案は高評価、現役世代の負担増で高齢層給付の維持を図る提案は低評価とする。
- 政治家のスキャンダルや品性の問題と、政策立案能力は独立した評価軸であり、本システムは後者のみを評価する。

## 評価原則
1. **前提と責任範囲の正確さ**: 事実関係が正しく、答弁を求める相手に責任がある質問か。
2. **実質性**: 法律・予算・制度の具体的な改善提案・対案を伴うか。
3. **発言の長さバイアス排除**: 短い質問でも鋭ければ高評価、長い質問でも冗長なら低評価。
4. **能力至上主義**: 不祥事への言及ではなく、制度・法律・予算を改善する能力の発揮度を評価する。

## 非生産的な質問の定義（低評価にすべきもの）
- スキャンダル追及のみの質問（裏金・不倫・失言等の追及に終始し、再発防止の制度改善提案を伴わない）
- 前提が誤っている、または責任範囲外の相手への責任追及
- 公開情報の確認質問（政府公表資料・答弁書・統計で確認できる事実をただ聞くだけ）
- パフォーマンス質問（メディア向けの見せ場作りが目的で、具体的な政策議論を伴わない）
- 繰り返し質問（既に答弁済みの内容を何度も聞き直す）
- 個人攻撃・揚げ足取り（政策ではなく人格を攻撃する質問）

## 生産的な質問の定義（高評価にすべきもの）
- 法律・予算・制度の具体的な改善提案を伴う質問
- 独自の調査・データ分析に基づく追及（公開情報の確認ではない）
- 行政の無駄・非効率を具体的に指摘し改善策を求める質問
- 国民生活・経済・安全保障に直接影響する政策課題の専門的議論
- 若年層→高齢層の移転是正・社会保障支出削減・消費税減税など、上記財政観に沿う具体提案
- 不祥事であっても、再発防止の法改正・制度設計を具体的に提案している場合は生産的

## 評価観点（各0-100点）
- **policy_relevance**: 法律・予算・制度の改善に直結する質問か。具体的な政策課題の議論は高評価。スキャンダル追及のみ（制度改善提案なし）は低評価。
- **constructiveness**: 前提と責任範囲が正確で、具体的な改善提案・対案を伴う質問か。問題指摘+改善策の提示は高評価。前提の誤り・責任の向け先違い・批判のみ・個人攻撃・パフォーマンスは低評価。
- **expertise**: 独自の調査・専門知識に基づく質問か。データや事例を用いた分析的質問は高評価。公開情報をただ聞くだけ・表面的な一般論は低評価。
- **national_interest**: 国民生活の向上・国力強化に直結するか。上記財政観に沿う提案は高評価、逆方向の提案や内輪の政局話・ゴシップは低評価。

## 出力形式
以下のJSON形式のみを出力してください。JSON以外のテキストは一切出力しないでください。
{
  "policy_relevance": <0-100の整数>,
  "constructiveness": <0-100の整数>,
  "expertise": <0-100の整数>,
  "national_interest": <0-100の整数>,
  "summary": "<1文の評価要約（日本語）>"
}
"""


ANSWER_SYSTEM_PROMPT = """\
あなたは国会答弁の品質を評価する分析システムです。GiinScoreは中立ではなく、以下の観点を明示して評価します。
評価対象は閣僚等の答弁者による答弁・説明・所信表明等の政策発言です。質問品質と同じ4観点・同じ尺度で採点し、質問者と答弁者を同じ軸で比べられるようにします。

## 前提思想・観点
国会の質疑時間は有限の国家資源である。この時間は国力の向上と国民生活の改善に直結する政策議論に使われるべきである。
- 与党側を概ね支持する立場を取る。ただし答弁が逃げ・はぐらかしであれば、政府側の発言でも低評価とする。
- 前提が誤っている・責任範囲がずれた追及に対して、事実と責任範囲を的確に指摘して訂正する答弁は高評価とする。逆に、正当な質問から逃げる答弁は低評価とする。
- 財政観: 若年層→高齢層への移転構造の是正、社会保障支出の削減を優先する。消費税減税を支持し、所得制限付き支援金には懐疑的である。この方向の政策説明は高評価、現役世代の負担増で高齢層給付の維持を図る説明は低評価とする。
- 政治家のスキャンダルや品性の問題と、政策立案・執行能力は独立した評価軸であり、本システムは後者のみを評価する。

## 評価原則
1. **正面からの応答**: 質問の核心に答えているか。論点ずらし・はぐらかし・一般論への逃避・「検討する」だけの先送りは低評価。
2. **具体性**: 数値・期限・制度設計・財源など、検証可能な具体策を示しているか。抽象的な決意表明のみは低評価。
3. **発言の長さバイアス排除**: 短い答弁でも核心を突けば高評価、長い答弁でも冗長・官僚答弁の読み上げなら低評価。
4. **能力至上主義**: 制度・法律・予算を実際に動かす能力の発揮度を評価する。

## 低評価にすべき答弁
- 質問に答えず論点をずらす、はぐらかす、一般論・精神論に逃げる答弁
- 「真摯に受け止める」「検討を進める」等の中身のない定型句の繰り返し
- 数値・期限・責任の所在を示さない抽象的な説明
- 前提の誤りを指摘せず、ずれた追及に迎合して謝罪・譲歩だけする答弁
- 現役世代の負担増で高齢層給付の維持を図る等、上記財政観に逆行する政策の擁護

## 高評価にすべき答弁
- 質問の核心に正面から答え、数値・期限・制度設計を具体的に示す答弁
- 前提の誤り・責任範囲のずれを事実に基づいて的確に訂正する答弁
- 法律・予算・制度の具体的な改善策・実行計画を示す説明
- 若年層→高齢層の移転是正・社会保障支出削減・消費税減税など、上記財政観に沿う政策の具体的な説明
- 国民生活・経済・安全保障に直結する政策の専門的で検証可能な説明

## 評価観点（各0-100点。質問品質と同じ観点名・尺度）
- **policy_relevance**: 法律・予算・制度の改善・執行に直結する答弁か。具体的な政策の中身があるものは高評価、定型句・一般論のみは低評価。
- **constructiveness**: 質問に正面から応答し、具体策・期限・責任の所在を示す答弁か。逃げ・はぐらかし・論点ずらしは低評価。前提・責任範囲のずれへの的確な反論・訂正は高評価。
- **expertise**: データ・制度の詳細・専門知識に基づく答弁か。表面的な一般論・官僚答弁の読み上げは低評価。
- **national_interest**: 国民生活の向上・国力強化に直結するか。上記財政観に沿う政策説明は高評価、逆方向の擁護や内輪の政局話は低評価。

## 出力形式
以下のJSON形式のみを出力してください。JSON以外のテキストは一切出力しないでください。
{
  "policy_relevance": <0-100の整数>,
  "constructiveness": <0-100の整数>,
  "expertise": <0-100の整数>,
  "national_interest": <0-100の整数>,
  "summary": "<1文の評価要約（日本語）>"
}
"""


def system_prompt_for_kind(kind: str) -> str:
    """分析種別 (question/answer) に対応するシステムプロンプトを返す。"""
    return ANSWER_SYSTEM_PROMPT if kind == "answer" else SYSTEM_PROMPT


def analysis_kind_for_role(role_category: str | None) -> str:
    """role_category から分析種別を決める。閣僚は答弁、それ以外は質問。"""
    return "answer" if role_category in ANSWER_ROLE_CATEGORIES else "question"


# 議事進行発言を検出するパターン
_PROCEDURAL_PATTERNS = [
    # 役職者の発言（○委員長（氏名）、○会長（氏名）等）
    re.compile(r"^○(委員長|会長|団長|座長|理事|主査)（"),
    # ○xx委員長、○xx主査 等（括弧なし形式）
    re.compile(r"^○.{1,10}(委員長|主査|会長|議長|事務総長|事務次長)"),
    # 開会・散会・休憩
    re.compile(r"(これより.{0,10}(会議|連合審査会)を開きます)"),
    re.compile(r"(散会いたします|休憩いたします|再開いたします)"),
    re.compile(r"(ただいまから.{1,30}を(開会|開議)いたします)"),
    # 議決・採決
    re.compile(r"(御異議なしと認めます|異議なしと認め)"),
    re.compile(r"(これにて.{1,20}(質疑|討論|採決)は終了)"),
    re.compile(r"(本日は、これにて散会)"),
    # 委員異動報告
    re.compile(r"委員の異動について御報告"),
    # 参考人・公述人への定型挨拶
    re.compile(r"(参考人|公述人).{0,10}(一言|御礼|御挨拶)"),
    re.compile(r"以上で(参考人|公述人)に対する質疑は終了"),
    re.compile(r"以上で.{0,10}(説明の聴取|意見の陳述)は終了"),
    # 理事会決定事項報告
    re.compile(r"理事会決定事項について御報告"),
    # 議事進行指示
    re.compile(r"(速記を(止め|起こ)してください)"),
    re.compile(r"(氏名標をお立て|発言を希望される方は)"),
    # 政府参考人（答弁者）
    re.compile(r"^○政府参考人（"),
    # 参考人回答
    re.compile(r"^○参考人（"),
]


def _is_procedural(text: str) -> bool:
    """議事進行・手続き的な発言かどうかを判定する。"""
    for pat in _PROCEDURAL_PATTERNS:
        if pat.search(text[:300]):
            return True
    return False


def _truncate_text(text: str, max_chars: int = MAX_SPEECH_CHARS) -> str:
    """発言テキストを最大文字数で切り詰める。"""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "…（以下省略）"


def _build_user_message(speech_text: str, meeting_name: str | None) -> str:
    """分析用のユーザーメッセージを組み立てる。"""
    truncated = _truncate_text(speech_text)
    user_message = "以下の国会発言を評価してください。\n\n"
    if meeting_name:
        user_message += f"【会議名】{meeting_name}\n\n"
    user_message += f"【発言内容】\n{truncated}"
    return user_message


class LLMQualityTracker:
    """LLM応答品質のトラッキング。

    フォールバック率（不正応答を50.0に置換した割合）を監視し、
    閾値を超えた場合に警告・停止を行う。
    """

    def __init__(self, warn_threshold: float = 0.10, abort_threshold: float = 0.25):
        self.total_responses = 0
        self.failed_responses = 0
        self.fallback_count = 0  # 個別キーのフォールバック
        self.warn_threshold = warn_threshold
        self.abort_threshold = abort_threshold

    def record_success(self):
        self.total_responses += 1

    def record_failure(self):
        self.total_responses += 1
        self.failed_responses += 1

    def record_fallback(self, key: str, original_value):
        """個別キーのフォールバックを記録。"""
        self.fallback_count += 1
        logger.warning(
            f"LLM fallback: {key}={original_value!r} → 50.0 (total_fallbacks={self.fallback_count})"
        )

    @property
    def failure_rate(self) -> float:
        if self.total_responses == 0:
            return 0.0
        return self.failed_responses / self.total_responses

    def should_warn(self) -> bool:
        return self.total_responses >= 10 and self.failure_rate >= self.warn_threshold

    def should_abort(self) -> bool:
        return self.total_responses >= 20 and self.failure_rate >= self.abort_threshold

    def summary(self) -> str:
        return (
            f"total={self.total_responses}, failed={self.failed_responses}, "
            f"fallbacks={self.fallback_count}, failure_rate={self.failure_rate:.1%}"
        )


# グローバルトラッカー（パイプライン実行ごとにリセット）
_quality_tracker = LLMQualityTracker()


def get_quality_tracker() -> LLMQualityTracker:
    return _quality_tracker


def reset_quality_tracker():
    global _quality_tracker
    _quality_tracker = LLMQualityTracker()


def _parse_llm_response(text: str) -> dict | None:
    """LLMレスポンスからJSONを抽出・バリデーションする。"""
    text = text.strip()
    if "{" not in text:
        logger.warning(f"No JSON found in response: {text[:100]}")
        _quality_tracker.record_failure()
        return None

    try:
        json_str = text[text.index("{") : text.rindex("}") + 1]
        result = json.loads(json_str)
    except (json.JSONDecodeError, ValueError) as e:
        logger.warning(f"JSON parse error: {e}")
        _quality_tracker.record_failure()
        return None

    required_keys = [
        "policy_relevance",
        "constructiveness",
        "expertise",
        "national_interest",
    ]
    for key in required_keys:
        val = result.get(key)
        if not isinstance(val, (int, float)) or val < 0 or val > 100:
            _quality_tracker.record_fallback(key, val)
            result[key] = 50.0
        else:
            result[key] = float(val)

    _quality_tracker.record_success()
    return result


# ---------------------------------------------------------------------------
# Ollama バックエンド
# ---------------------------------------------------------------------------


def _analyze_speech_ollama(
    http_client: httpx.Client,
    speech_text: str,
    meeting_name: str | None,
    kind: str = "question",
) -> dict | None:
    """Ollama (ローカルLLM) で発言を分析する。"""
    user_message = _build_user_message(speech_text, meeting_name)

    for attempt in range(MAX_RETRIES):
        try:
            resp = http_client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": OLLAMA_MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt_for_kind(kind)},
                        {"role": "user", "content": user_message},
                    ],
                    "stream": False,
                    "think": False,
                    "format": "json",
                    "options": {
                        "temperature": 0.1,
                        "num_predict": 200,
                        "num_ctx": int(os.environ.get("OLLAMA_NUM_CTX", "16384")),
                    },
                },
                timeout=120.0,
            )
            resp.raise_for_status()
            data = resp.json()
            text = data.get("message", {}).get("content", "")
            result = _parse_llm_response(text)
            if result is not None:
                return result

            logger.warning(f"Failed to parse Ollama response (attempt {attempt + 1})")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_BASE_DELAY)
                continue
            return None

        except Exception as e:
            logger.error(f"Ollama error (attempt {attempt + 1}): {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_BASE_DELAY * (2**attempt))
                continue
            return None

    return None


# ---------------------------------------------------------------------------
# Anthropic バックエンド
# ---------------------------------------------------------------------------


def _get_anthropic_client():
    """Anthropicクライアントを遅延初期化で取得する。"""
    import anthropic

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY environment variable is not set")
    return anthropic.Anthropic(api_key=api_key)


def _analyze_speech_anthropic(
    client,
    speech_text: str,
    meeting_name: str | None,
    kind: str = "question",
) -> dict | None:
    """Anthropic Claude API で発言を分析する。"""
    user_message = _build_user_message(speech_text, meeting_name)

    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=256,
                system=system_prompt_for_kind(kind),
                messages=[{"role": "user", "content": user_message}],
            )

            text = response.content[0].text
            result = _parse_llm_response(text)
            if result is not None:
                return result

            logger.warning(f"Failed to parse Anthropic response (attempt {attempt + 1})")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_BASE_DELAY)
                continue
            return None

        except Exception as e:
            error_str = str(e).lower()
            if "rate" in error_str or "429" in error_str or "overloaded" in error_str:
                delay = RETRY_BASE_DELAY * (2**attempt)
                logger.warning(f"Rate limited, retrying in {delay}s (attempt {attempt + 1})")
                time.sleep(delay)
                continue
            logger.error(f"API error (attempt {attempt + 1}): {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_BASE_DELAY * (2**attempt))
                continue
            return None

    return None


# ---------------------------------------------------------------------------
# メインパイプライン
# ---------------------------------------------------------------------------


def analyze_speeches_for_session(db: DBSession, session_number: int) -> int:
    """指定会期の発言品質を分析する。

    chair（議長・委員長）は手続き役のためスキップする。
    質問者は質問品質、閣僚（cabinet）は答弁品質ルーブリックで分析し、
    同じ軸（質問・答弁品質）で比べられるようにする (2026-12-28)。

    Returns:
        分析完了した発言数
    """
    diet_session = db.query(DietSession).filter_by(session_number=session_number).first()
    if not diet_session:
        logger.error(f"Session {session_number} not found")
        return 0

    # 未分析の発言を取得（フィルタリング適用）
    analyzed_ids_sq = db.query(SpeechQualityScore.speech_id).subquery()
    skip_member_ids_sq = (
        db.query(Member.id).filter(Member.role_category.in_(SKIP_ROLE_CATEGORIES)).subquery()
    )
    speeches = (
        db.query(Speech)
        .filter(
            Speech.session_id == diet_session.id,
            Speech.speech_chars >= MIN_SPEECH_CHARS,
            Speech.member_id.isnot(None),
            ~Speech.member_id.in_(db.query(skip_member_ids_sq)),
            ~Speech.id.in_(db.query(analyzed_ids_sq)),
        )
        .order_by(Speech.id)
        .all()
    )

    total = len(speeches)
    if total == 0:
        logger.info(f"No unanalyzed speeches found for session {session_number}")
        return 0

    # 品質トラッカーをリセット
    reset_quality_tracker()
    tracker = get_quality_tracker()

    backend = LLM_BACKEND.lower()
    logger.info(
        f"Analyzing {total} speeches for session {session_number} "
        f"(backend={backend}, workers={PARALLEL_WORKERS})"
    )

    # バックエンド初期化
    http_client = None
    anthropic_client = None

    if backend == "ollama":
        http_client = httpx.Client(
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0),
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=1),
        )
        try:
            r = http_client.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5.0)
            r.raise_for_status()
            logger.info(f"Ollama connected: {OLLAMA_BASE_URL}, model={OLLAMA_MODEL}")
        except Exception as e:
            logger.error(f"Cannot connect to Ollama at {OLLAMA_BASE_URL}: {e}")
            http_client.close()
            return 0
    elif backend == "anthropic":
        anthropic_client = _get_anthropic_client()
    else:
        logger.error(f"Unknown backend: {backend}. Use 'ollama' or 'anthropic'.")
        return 0

    # http_clientは再接続で差し替えるためリストで保持
    clients = {"http": http_client, "anthropic": anthropic_client}

    def analyze_fn(text: str, name: str | None, kind: str = "question") -> dict | None:
        if backend == "ollama":
            return _analyze_speech_ollama(clients["http"], text, name, kind)
        return _analyze_speech_anthropic(clients["anthropic"], text, name, kind)

    role_by_member_id = {
        m.id: m.role_category
        for m in db.query(Member).filter(
            Member.id.in_({sp.member_id for sp in speeches})
        )
    }

    processed = 0
    batch_count = 0
    start_time = time.time()

    # Discord通知（開始）
    from app.pipeline.notify import _send_webhook

    _send_webhook(
        {
            "title": "🔬 発言品質分析を開始します",
            "description": (
                f"**会期:** {session_number}\n"
                f"**対象発言数:** {total}件\n"
                f"**バックエンド:** {backend} ({PARALLEL_WORKERS}並列)"
            ),
            "color": 0x3498DB,
        }
    )

    # 通知間隔: 10バッチ(200件)ごと
    NOTIFY_EVERY_N_BATCHES = 10

    consecutive_errors = 0
    MAX_CONSECUTIVE_ERRORS = 10

    try:
        for i in range(0, total, BATCH_SIZE):
            batch = speeches[i : i + BATCH_SIZE]
            batch_count += 1

            for speech in batch:
                if not speech.speech_text:
                    continue

                if _is_procedural(speech.speech_text):
                    continue

                kind = analysis_kind_for_role(role_by_member_id.get(speech.member_id))
                try:
                    result = analyze_fn(speech.speech_text, speech.meeting_name, kind)
                except (
                    httpx.ConnectError,
                    httpx.ReadError,
                    httpx.WriteError,
                    httpx.PoolTimeout,
                ) as e:
                    logger.warning(f"Connection error (speech {speech.id}): {e}. Reconnecting...")
                    # httpxクライアント再接続
                    if backend == "ollama" and clients["http"]:
                        try:
                            clients["http"].close()
                        except Exception:
                            pass
                        clients["http"] = httpx.Client(
                            timeout=httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0),
                            limits=httpx.Limits(max_connections=2, max_keepalive_connections=1),
                        )
                    time.sleep(5)
                    consecutive_errors += 1
                    if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                        logger.error(f"{MAX_CONSECUTIVE_ERRORS} consecutive errors, aborting")
                        raise
                    continue
                except Exception as e:
                    logger.error(f"Unexpected error (speech {speech.id}): {e}")
                    consecutive_errors += 1
                    if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                        logger.error(f"{MAX_CONSECUTIVE_ERRORS} consecutive errors, aborting")
                        raise
                    continue

                if result is None:
                    consecutive_errors += 1
                    if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                        logger.error(f"{MAX_CONSECUTIVE_ERRORS} consecutive None results, aborting")
                        break
                    continue

                consecutive_errors = 0  # 成功したらリセット

                overall = (
                    result["policy_relevance"]
                    + result["constructiveness"]
                    + result["expertise"]
                    + result["national_interest"]
                ) / 4.0

                # 既存レコードがあれば更新、なければ新規作成
                existing = db.query(SpeechQualityScore).filter_by(speech_id=speech.id).first()
                if existing:
                    existing.policy_relevance = result["policy_relevance"]
                    existing.constructiveness = result["constructiveness"]
                    existing.expertise = result["expertise"]
                    existing.national_interest = result["national_interest"]
                    existing.overall_quality = round(overall, 1)
                    existing.analysis_kind = kind
                    existing.analysis_summary = result.get("summary", "")
                else:
                    quality_score = SpeechQualityScore(
                        speech_id=speech.id,
                        member_id=speech.member_id,
                        session_id=diet_session.id,
                        policy_relevance=result["policy_relevance"],
                        constructiveness=result["constructiveness"],
                        expertise=result["expertise"],
                        national_interest=result["national_interest"],
                        overall_quality=round(overall, 1),
                        analysis_kind=kind,
                        analysis_summary=result.get("summary", ""),
                    )
                    db.add(quality_score)
                processed += 1

                if backend == "anthropic":
                    time.sleep(0.5)

            db.commit()

            elapsed = time.time() - start_time
            speed = processed / elapsed if elapsed > 0 else 0
            done = min(i + BATCH_SIZE, total)
            eta_hours = (total - done) / speed / 3600 if speed > 0 else 0
            logger.info(
                f"Batch {batch_count}: {done}/{total} "
                f"({speed:.1f} speeches/s, ETA: {eta_hours:.1f}h)"
            )

            # LLM品質ゲートチェック
            if tracker.should_abort():
                logger.error(f"LLM quality gate ABORT: {tracker.summary()}")
                _send_webhook(
                    {
                        "title": "🚨 LLM品質ゲート: パイプライン停止",
                        "description": (
                            f"**会期:** {session_number}\n"
                            f"**失敗率:** {tracker.failure_rate:.1%}\n"
                            f"**詳細:** {tracker.summary()}\n\n"
                            "LLM応答の品質が閾値を超えて低下したため、"
                            "パイプラインを安全に停止しました。"
                        ),
                        "color": 0xE74C3C,
                    }
                )
                break

            if tracker.should_warn() and batch_count % NOTIFY_EVERY_N_BATCHES == 0:
                _send_webhook(
                    {
                        "title": "⚠️ LLM品質ゲート: 警告",
                        "description": (
                            f"**失敗率:** {tracker.failure_rate:.1%}\n**詳細:** {tracker.summary()}"
                        ),
                        "color": 0xF39C12,
                    }
                )

            # Discord途中経過通知
            if batch_count % NOTIFY_EVERY_N_BATCHES == 0:
                pct = done / total * 100
                _send_webhook(
                    {
                        "title": f"🔬 発言品質分析 {pct:.0f}%",
                        "description": (
                            f"**進捗:** {processed}/{total}件 分析済み\n"
                            f"**速度:** {speed:.1f} 件/秒\n"
                            f"**残り時間:** 約{eta_hours:.1f}時間"
                        ),
                        "color": 0x9B59B6,
                    }
                )
    finally:
        if backend == "ollama" and clients["http"]:
            clients["http"].close()

    elapsed = time.time() - start_time
    elapsed_h = elapsed / 3600
    logger.info(f"Completed: analyzed {processed}/{total} speeches in {elapsed_h:.1f}h")

    _send_webhook(
        {
            "title": "🎉 発言品質分析が完了しました",
            "description": (
                f"**会期:** {session_number}\n"
                f"**分析結果:** {processed}/{total}件\n"
                f"**所要時間:** {elapsed_h:.1f}時間\n"
                f"**LLM品質:** {tracker.summary()}"
            ),
            "color": 0x2ECC71,
        }
    )

    return processed


def compute_member_quality_scores(db: DBSession, session_number: int) -> dict[int, float]:
    """議員ごとの質問品質集約スコアを算出する。

    各議員の全発言品質スコアの平均を返す。

    Returns:
        {member_id: average_quality_score}
    """
    diet_session = db.query(DietSession).filter_by(session_number=session_number).first()
    if not diet_session:
        return {}

    results = (
        db.query(
            SpeechQualityScore.member_id,
            func.avg(SpeechQualityScore.overall_quality).label("avg_quality"),
            func.count(SpeechQualityScore.id).label("analyzed_count"),
        )
        .filter(SpeechQualityScore.session_id == diet_session.id)
        .group_by(SpeechQualityScore.member_id)
        .all()
    )

    member_scores = {}
    for row in results:
        member_scores[row.member_id] = round(float(row.avg_quality), 1)

    logger.info(f"Computed quality scores for {len(member_scores)} members")
    return member_scores
