"""access keys for GIS programs, links for invitations and new passwords

Revision ID: 0002
Revises: 0001
"""

from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def _base() -> list[sa.Column]:
    now = sa.text('now()')
    return [
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=now, nullable=False),
    ]


def _ref(column: str, target: str, nullable: bool = False) -> list:
    return [
        sa.Column(column, sa.Uuid(), nullable=nullable),
        sa.ForeignKeyConstraint([column], [target], ondelete='CASCADE'),
    ]


def upgrade() -> None:
    op.create_table('access_key', *_base(),
    *_ref('project_id', 'project.id'),
    *_ref('user_id', 'app_user.id'),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_access_key')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_access_key_token_hash')),
    )
    op.create_table('account_link', *_base(),
    *_ref('org_id', 'organization.id'),
    *_ref('created_by', 'app_user.id'),
    *_ref('user_id', 'app_user.id', nullable=True),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('role', sa.String(length=20), nullable=True),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_account_link')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_account_link_token_hash')),
    sa.CheckConstraint("role IN ('viewer', 'inspector', 'editor', 'admin', 'owner')", name=op.f('ck_account_link_role')),
    )
    for table, columns in (('access_key', ('project_id', 'user_id')), ('account_link', ('org_id', 'created_by', 'user_id'))):
        for c in columns:
            op.create_index(op.f(f'ix_{table}_{c}'), table, [c], unique=False)


def downgrade() -> None:
    op.drop_table('account_link')
    op.drop_table('access_key')
