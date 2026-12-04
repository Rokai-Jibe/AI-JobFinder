"""cache de crawl partage et creneaux de politesse par domaine

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('crawl_cache',
    sa.Column('key', sa.String(length=64), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('domain', sa.String(length=255), nullable=False),
    sa.Column('final_url', sa.Text(), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('api_json', sa.Text(), nullable=True),
    sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('key')
    )
    op.create_index(op.f('ix_crawl_cache_domain'), 'crawl_cache', ['domain'], unique=False)
    op.create_index(op.f('ix_crawl_cache_fetched_at'), 'crawl_cache', ['fetched_at'], unique=False)
    op.create_table('domain_slots',
    sa.Column('domain', sa.String(length=255), nullable=False),
    sa.Column('next_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('domain')
    )


def downgrade():
    op.drop_table('domain_slots')
    op.drop_index(op.f('ix_crawl_cache_fetched_at'), table_name='crawl_cache')
    op.drop_index(op.f('ix_crawl_cache_domain'), table_name='crawl_cache')
    op.drop_table('crawl_cache')
