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


REPAIR_LEGACY_SQL = """
UPDATE career_report_requirements
SET effective_priority = reviewer_value,
    expected_version = GREATEST(expected_version, 2),
    applied_override_version = GREATEST(expected_version, 2),
    updated_at = GREATEST(updated_at, clock_timestamp())
WHERE reviewer_value IS NOT NULL
  AND (
      effective_priority IS DISTINCT FROM reviewer_value
      OR expected_version < 2
      OR applied_override_version IS DISTINCT FROM GREATEST(expected_version, 2)
  )
"""

VALIDATE_LEGACY_SQL = """
DO $$
DECLARE
    bad integer;
BEGIN
    SELECT count(*) INTO bad
    FROM career_report_requirements
    WHERE (
        reviewer_value IS NULL
        AND NOT (
            applied_override_version IS NULL
            AND expected_version = 1
            AND effective_priority IS NOT DISTINCT FROM extracted_priority
        )
    ) OR (
        reviewer_value IS NOT NULL
        AND NOT (
            applied_override_version IS NOT NULL
            AND effective_priority IS NOT NULL
            AND expected_version >= 2
            AND applied_override_version = expected_version
            AND effective_priority = reviewer_value
        )
    );
    IF bad > 0 THEN
        RAISE EXCEPTION 'override snapshot repair left % invalid rows', bad;
    END IF;
END;
$$;
"""


def upgrade() -> None:
    op.execute("LOCK TABLE career_report_requirements IN ACCESS EXCLUSIVE MODE")
    op.execute(
        "ALTER TABLE career_report_requirements DISABLE TRIGGER career_report_requirements_guard"
    )
    op.execute(REPAIR_LEGACY_SQL)
    op.execute(
        "ALTER TABLE career_report_requirements ENABLE TRIGGER career_report_requirements_guard"
    )
    op.execute(VALIDATE_LEGACY_SQL)
    _replace_constraint(NEW_CONSTRAINT_SQL)


def downgrade() -> None:
    op.execute("LOCK TABLE career_report_requirements IN ACCESS EXCLUSIVE MODE")
    _replace_constraint(OLD_CONSTRAINT_SQL)
