"""Reconcile previously applied 0014 and reconstruct known missing order events."""

from alembic import context, op

revision = "0015_step5_recover_order_history"
down_revision = "0014_step5_db_schema_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uniqueness = context.script.get_revision(down_revision).module
    uniqueness._lock_uniqueness_tables(repair_history=True)
    uniqueness._verify_retained_indexes(restore_missing=True)

    # Original offline 0010 omitted the history for orders already present in 0009.
    # Only recover the milestones recorded on the order itself. SYSTEM marks a
    # reconstruction when the original actor role is unknown.
    op.execute(
        """
        INSERT INTO order_status_events (id, order_id, from_status, to_status, actor_role, note, created_at)
        SELECT gen_random_uuid(), o.id, NULL, 'CONFIRMED', 'SYSTEM',
               'Reconstructed from the recorded order confirmation.', o.confirmed_at
        FROM orders o
        WHERE o.confirmed_at IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM order_status_events e WHERE e.order_id = o.id AND e.to_status = 'CONFIRMED'
        );
        """
    )
    op.execute(
        """
        INSERT INTO order_status_events (id, order_id, from_status, to_status, actor_role, note, created_at)
        SELECT gen_random_uuid(), o.id, 'CONFIRMED', 'CANCELLED', COALESCE(o.cancelled_by_role, 'SYSTEM'),
               CASE WHEN o.cancellation_reason IS NULL THEN 'Reconstructed from the recorded order cancellation.'
                    ELSE 'Reconstructed from the recorded order cancellation: ' || o.cancellation_reason END,
               o.cancelled_at
        FROM orders o
        WHERE o.status = 'CANCELLED' AND o.cancelled_at >= o.confirmed_at AND NOT EXISTS (
            SELECT 1 FROM order_status_events e WHERE e.order_id = o.id AND e.to_status = 'CANCELLED'
        );
        """
    )
    op.execute(
        """
        DO $step5_missing_history$
        DECLARE
            unresolved BIGINT;
        BEGIN
            SELECT count(*) INTO unresolved FROM orders o
            WHERE o.status = 'CANCELLED' AND NOT EXISTS (
                SELECT 1 FROM order_status_events e WHERE e.order_id = o.id AND e.to_status = 'CANCELLED'
            );
            IF unresolved > 0 THEN
                RAISE WARNING '% cancelled order(s) lack a usable cancellation timestamp; review their history manually.',
                    unresolved;
            END IF;
        END
        $step5_missing_history$;
        """
    )


def downgrade() -> None:
    # Reconstructed history and re-established uniqueness are valid at 0014 too.
    # Downgrading the revision must not remove audit records or weaken uniqueness.
    pass
