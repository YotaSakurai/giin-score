"""レビュー本人確認（編集用トークン）のテスト。

- 作成時に編集用トークンを一度だけ返し、DBにはハッシュのみ保存する
- 編集・削除・POST上書きはトークン必須。reviewer_id の一致では認可しない
- 一覧レスポンスに reviewer_id / トークンハッシュを含めない
- トークン未発行の既存レビューは一般ユーザーが編集・削除・上書きできない
"""

import hashlib

from app.models.member import Member
from app.models.review import UserReview
from app.models.session import DietSession

TOKEN_HEADER = "X-Review-Edit-Token"


def _setup_member(db):
    db.add(DietSession(id=1, session_number=215, kind="通常"))
    db.add(Member(id=1, name="レビュー対象議員", chamber="representatives"))
    db.commit()


def _create(client, reviewer_id="author-001", comment="元のコメント"):
    resp = client.post(
        "/api/v1/members/1/reviews",
        json={
            "reviewer_id": reviewer_id,
            "legislative_activity": 50,
            "voting_behavior": 50,
            "policy_influence": 50,
            "transparency": 50,
            "question_quality": 50,
            "comment": comment,
        },
    )
    assert resp.status_code == 200
    return resp.json()


class TestReviewEditToken:
    def test_create_returns_token_once_and_stores_hash_only(self, client, db):
        _setup_member(db)
        created = _create(client)
        token = created["edit_token"]
        assert token
        assert "reviewer_id" not in created

        stored = db.query(UserReview).filter_by(id=created["id"]).first()
        assert stored.edit_token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert stored.edit_token_hash != token

        # 一覧ではトークンも reviewer_id もハッシュも返らない
        items = client.get("/api/v1/members/1/reviews").json()["items"]
        assert len(items) == 1
        assert "reviewer_id" not in items[0]
        assert "edit_token_hash" not in items[0]
        assert not items[0].get("edit_token")

    def test_update_without_token_rejected(self, client, db):
        _setup_member(db)
        created = _create(client)
        resp = client.put(
            f"/api/v1/reviews/{created['id']}",
            json={"comment": "乗っ取り"},
        )
        assert resp.status_code == 403

    def test_update_with_wrong_token_rejected(self, client, db):
        _setup_member(db)
        created = _create(client)
        other = _create(client, reviewer_id="other-001")
        # 他人のレビューのトークンでは編集できない
        resp = client.put(
            f"/api/v1/reviews/{created['id']}",
            json={"comment": "乗っ取り"},
            headers={TOKEN_HEADER: other["edit_token"]},
        )
        assert resp.status_code == 403

    def test_update_with_correct_token_succeeds(self, client, db):
        _setup_member(db)
        created = _create(client)
        resp = client.put(
            f"/api/v1/reviews/{created['id']}",
            json={"comment": "更新しました"},
            headers={TOKEN_HEADER: created["edit_token"]},
        )
        assert resp.status_code == 200
        assert resp.json()["comment"] == "更新しました"
        assert not resp.json().get("edit_token")

    def test_delete_requires_correct_token(self, client, db):
        _setup_member(db)
        created = _create(client)
        # トークンなし・reviewer_id指定のみでは削除できない
        assert client.delete(f"/api/v1/reviews/{created['id']}").status_code == 403
        assert (
            client.delete(
                f"/api/v1/reviews/{created['id']}?reviewer_id=author-001"
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/api/v1/reviews/{created['id']}",
                headers={TOKEN_HEADER: "wrong-token"},
            ).status_code
            == 403
        )
        resp = client.delete(
            f"/api/v1/reviews/{created['id']}",
            headers={TOKEN_HEADER: created["edit_token"]},
        )
        assert resp.status_code == 200
        assert client.get("/api/v1/members/1/reviews").json()["total"] == 0

    def test_post_overwrite_with_leaked_reviewer_id_rejected(self, client, db):
        """reviewer_id を知っていても、トークンなしでは上書きできない。"""
        _setup_member(db)
        created = _create(client)
        resp = client.post(
            "/api/v1/members/1/reviews",
            json={
                "reviewer_id": "author-001",
                "legislative_activity": 0,
                "voting_behavior": 0,
                "policy_influence": 0,
                "transparency": 0,
                "question_quality": 0,
                "comment": "乗っ取り",
            },
        )
        assert resp.status_code == 403
        items = client.get("/api/v1/members/1/reviews").json()["items"]
        assert items[0]["comment"] == "元のコメント"

        # 正しいトークンがあれば上書き更新できる（トークンは再発行しない）
        resp = client.post(
            "/api/v1/members/1/reviews",
            json={
                "reviewer_id": "author-001",
                "legislative_activity": 90,
                "voting_behavior": 90,
                "policy_influence": 90,
                "transparency": 90,
                "question_quality": 90,
                "comment": "更新しました",
            },
            headers={TOKEN_HEADER: created["edit_token"]},
        )
        assert resp.status_code == 200
        assert resp.json()["comment"] == "更新しました"
        assert not resp.json().get("edit_token")

    def test_legacy_review_without_token_is_locked(self, client, db):
        """トークン導入前の既存レビューは編集・削除・上書き不可。"""
        _setup_member(db)
        legacy = UserReview(
            member_id=1,
            reviewer_id="legacy-001",
            legislative_activity=50,
            voting_behavior=50,
            policy_influence=50,
            transparency=50,
            question_quality=50,
            total=50,
            comment="既存レビュー",
            edit_token_hash=None,
        )
        db.add(legacy)
        db.commit()

        assert (
            client.put(
                f"/api/v1/reviews/{legacy.id}",
                json={"comment": "書き換え"},
                headers={TOKEN_HEADER: "anything"},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/api/v1/reviews/{legacy.id}",
                headers={TOKEN_HEADER: "anything"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/members/1/reviews",
                json={
                    "reviewer_id": "legacy-001",
                    "legislative_activity": 0,
                    "voting_behavior": 0,
                    "policy_influence": 0,
                    "transparency": 0,
                    "question_quality": 0,
                },
            ).status_code
            == 403
        )
