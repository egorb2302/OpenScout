from collections.abc import Sequence

from alembic import op

revision = "0012_s07_override_shape"
down_revision = "0011_s07_rep_consistency"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

NEW_CONSTRAINT_SQL = """
(reviewer_value IS NULL AND applied_override_version IS NULL
 AND expected_version = 1 AND effective_priority IS NOT DISTINCT FROM extracted_priority)
OR
(reviewer_value IS NOT NULL AND applied_override_version IS NOT NULL
 AND effective_priority IS NOT NULL AND applied_override_version = expected_version
 AND expected_version >= 2 AND effective_priority = reviewer_value)
"""

OLD_CONSTRAINT_SQL = """
(reviewer_value IS NULL AND applied_override_version IS NULL
 AND expected_version = 1 AND effective_priority IS NOT DISTINCT FROM extracted_priority)
OR
(reviewer_value IS NOT NULL AND applied_override_version = expected_version
 AND expected_version >= 2 AND effective_priority = reviewer_value)
"""


def _replace_constraint(definition: str) -> None:
    op.execute(
        "ALTER TABLE career_report_requirements "
        "DROP CONSTRAINT ck_career_report_requirements_override_shape"
    )
    op.execute(
        "ALTER TABLE career_report_requirements "
        "ADD CONSTRAINT ck_career_report_requirements_override_shape "
        f"CHECK ({definition})"
    )


def upgrade() -> None:
    op.execute("LOCK TABLE career_report_requirements IN ACCESS EXCLUSIVE MODE")
    _replace_constraint(NEW_CONSTRAINT_SQL)


def downgrade() -> None:
    op.execute("LOCK TABLE career_report_requirements IN ACCESS EXCLUSIVE MODE")
    _replace_constraint(OLD_CONSTRAINT_SQL)
