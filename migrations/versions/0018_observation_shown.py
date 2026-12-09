"""The person can record that they showed a confirmed value to a doctor.

The third stamp (◉) was drawn nowhere: nothing in the record said a value had been shown.
This table is that fact — "shown", never "seen by". The view gains `shown_on` at its end
(CREATE OR REPLACE VIEW can only append). The base table stays off health_readonly; the view
runs as owner, like the rest of v_observations.
"""
from __future__ import annotations

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

_COLUMNS = """o.id, o.user_id, ot.code AS type_code, uk.name AS name_uk, ot.category, ot.specimen,
               o.effective_at, o.value_type, o.value_numeric, o.comparator, o.value_text,
               o.unit, o.value_canonical, ot.canonical_unit, o.ref_min, o.ref_max, o.status,
               o.result_status, o.context, o.group_id, o.panel_id, o.notes,
               ot.loinc_code, f.name AS facility"""
_JOINS = """
          FROM observations o
          JOIN observation_types ot ON ot.id = o.type_id
          LEFT JOIN observation_type_names uk ON uk.type_id = ot.id AND uk.lang = 'uk'
          LEFT JOIN panels p ON p.id = o.panel_id
          LEFT JOIN facilities f ON f.id = p.facility_id"""
_WHERE = " WHERE o.review_status = 'approved' AND o.deleted_at IS NULL;"


def upgrade() -> None:
    op.execute(
        """
    CREATE TABLE observation_shown (
        observation_id UUID PRIMARY KEY REFERENCES observations(id) ON DELETE CASCADE,
        user_id        UUID NOT NULL REFERENCES users(id),
        visit_id       UUID REFERENCES doctor_visits(id) ON DELETE SET NULL,
        shown_on       DATE NOT NULL,
        created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX idx_observation_shown_user ON observation_shown (user_id);
    """
    )
    op.execute(
        f"""
    CREATE OR REPLACE VIEW v_observations AS
        SELECT {_COLUMNS},
               o.time_precision,
               s.shown_on
        {_JOINS}
          LEFT JOIN observation_shown s ON s.observation_id = o.id
        {_WHERE}
    GRANT SELECT ON v_observations TO health_readonly;
    """
    )


def downgrade() -> None:
    op.execute(
        f"""
    DROP VIEW v_observations;
    CREATE VIEW v_observations AS
        SELECT {_COLUMNS},
               o.time_precision
        {_JOINS}
        {_WHERE}
    GRANT SELECT ON v_observations TO health_readonly;
    DROP TABLE observation_shown;
    """
    )
