"""add edit_token_hash to user_reviews

レビュー編集・削除の本人確認を、公開レスポンスに含まれていた
reviewer_id の一致から、作成時に一度だけ返す編集用トークン
（DBにはSHA-256ハッシュのみ保存）に切り替える。
既存行はNULLのまま = 一般ユーザーは編集・削除不可（管理者のみ）。

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'user_reviews',
        sa.Column('edit_token_hash', sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('user_reviews', 'edit_token_hash')
