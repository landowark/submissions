"""add preceding and following proceduretype

Revision ID: 8ca864bb5f61
Revises: 1f64ca388419
Create Date: 2026-12-29 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '8ca864bb5f61'
down_revision = '768cad964ebe'
branch_labels = None
depends_on = None


def _rebuild_proceduretype(changes) -> None:
    """
    Run batch changes on _proceduretype with SQLite's foreign keys off.
    NOTE: SQLite can't add or drop a foreign key in place, so batch mode copies _proceduretype into a new table and
    drops the old one. Other tables reference _proceduretype, and backend/db/__init__.py turns foreign_keys ON for
    every connection (Alembic's too, through env.py's model import), so the DROP fails with "FOREIGN KEY constraint
    failed". Rows keep their ids, so the references are still valid afterwards; foreign_key_check proves it.
    """
    op.execute("PRAGMA foreign_keys=OFF")
    with op.batch_alter_table('_proceduretype', schema=None) as batch_op:
        changes(batch_op)
    problems = op.get_bind().exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    op.execute("PRAGMA foreign_keys=ON")
    if problems:
        raise RuntimeError(f"Foreign key problems after rebuilding _proceduretype: {problems}")


def upgrade() -> None:
    def changes(batch_op):
        batch_op.add_column(sa.Column('preceding_proceduretype_id', sa.INTEGER(), nullable=True))
        batch_op.add_column(sa.Column('following_proceduretype_id', sa.INTEGER(), nullable=True))
        batch_op.create_foreign_key('fk_ptpreceding_id', '_proceduretype', ['preceding_proceduretype_id'], ['id'], ondelete="SET NULL")
        batch_op.create_foreign_key('fk_ptfollowing_id', '_proceduretype', ['following_proceduretype_id'], ['id'], ondelete="SET NULL")
    _rebuild_proceduretype(changes)


def downgrade() -> None:
    def changes(batch_op):
        batch_op.drop_constraint('fk_ptfollowing_id', type_='foreignkey')
        batch_op.drop_constraint('fk_ptpreceding_id', type_='foreignkey')
        batch_op.drop_column('following_proceduretype_id')
        batch_op.drop_column('preceding_proceduretype_id')
    _rebuild_proceduretype(changes)