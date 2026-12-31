"""following proceduretype one to many

Revision ID: fc1fad449f06
Revises: 0672f47d1ca3
Create Date: 2026-12-30 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'fc1fad449f06'
down_revision = '0672f47d1ca3'
branch_labels = None
depends_on = None


def _rebuild_proceduretype(changes) -> None:
    """
    Run batch changes on _proceduretype with SQLite's foreign keys off.
    NOTE: See 8ca864bb5f61: dropping a foreign key makes batch mode rebuild the table, and the DROP of the old one fails
    while other tables' foreign keys are enforced. Ids are kept, so foreign_key_check proves the references afterwards.
    """
    op.execute("PRAGMA foreign_keys=OFF")
    with op.batch_alter_table('_proceduretype', schema=None) as batch_op:
        changes(batch_op)
    problems = op.get_bind().exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    op.execute("PRAGMA foreign_keys=ON")
    if problems:
        raise RuntimeError(f"Foreign key problems after rebuilding _proceduretype: {problems}")


def upgrade() -> None:
    # NOTE: First, before the UPDATE below: once a data change opens a transaction, SQLite ignores this pragma.
    op.execute("PRAGMA foreign_keys=OFF")
    bind = op.get_bind()
    # NOTE: Move each "A is followed by B" link onto B as "B is preceded by A", the only place it's stored from now on.
    #  Stop instead of guessing if B already names a different preceding type.
    conflicts = bind.exec_driver_sql(
        "SELECT a.name, b.name, c.name FROM _proceduretype a "
        "JOIN _proceduretype b ON b.id = a.following_proceduretype_id "
        "JOIN _proceduretype c ON c.id = b.preceding_proceduretype_id "
        "WHERE b.preceding_proceduretype_id != a.id"
    ).fetchall()
    if conflicts:
        raise RuntimeError("These types are followed by one type but that type is preceded by another; fix them first "
                            f"(following type, its follower, the follower's preceding type): {conflicts}")
    bind.exec_driver_sql(
        "UPDATE _proceduretype SET preceding_proceduretype_id = "
        "(SELECT a.id FROM _proceduretype a WHERE a.following_proceduretype_id = _proceduretype.id ORDER BY a.id LIMIT 1) "
        "WHERE preceding_proceduretype_id IS NULL "
        "AND id IN (SELECT following_proceduretype_id FROM _proceduretype WHERE following_proceduretype_id IS NOT NULL)"
    )                                                          

    def changes(batch_op):
            batch_op.drop_constraint('fk_ptfollowing_id', type_='foreignkey')
            batch_op.drop_column('following_proceduretype_id')
    _rebuild_proceduretype(changes)


def downgrade() -> None:
    def changes(batch_op):
        batch_op.add_column(sa.Column('following_proceduretype_id', sa.INTEGER(), nullable=True))
        batch_op.create_foreign_key('fk_ptfollowing_id', '_proceduretype', ['following_proceduretype_id'], ['id'], ondelete="SET NULL")
    _rebuild_proceduretype(changes)
    # NOTE: Lossy: the old column holds one follower, so a type with several keeps only the lowest id.
    op.get_bind().exec_driver_sql(
        "UPDATE _proceduretype SET following_proceduretype_id = "
        "(SELECT MIN(b.id) FROM _proceduretype b WHERE b.preceding_proceduretype_id = _proceduretype.id)"
    )