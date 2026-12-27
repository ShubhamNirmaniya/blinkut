"""Every product is a flash product unless its waiting room is turned off."""

from alembic import op

revision = "004"
down_revision = "003"


def upgrade() -> None:
    op.execute("ALTER TABLE inventory.stock ALTER COLUMN is_flash SET DEFAULT true")
    # Existing products are switched too, with events so the catalog hears about it.
    op.execute(
        """
        WITH s AS (
            UPDATE inventory.stock SET is_flash = true, version = version + 1
             WHERE NOT is_flash
            RETURNING *
        )
        INSERT INTO inventory.outbox (type, group_key, payload, correlation_id)
        SELECT 'stock.updated', store_id || ':' || product_id,
               jsonb_build_object(
                   'store_id', store_id, 'product_id', product_id, 'name', name,
                   'is_flash', is_flash, 'total', total, 'held', held, 'sold', sold,
                   'available', total - held - sold, 'version', version),
               'migration-004'
          FROM s
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE inventory.stock ALTER COLUMN is_flash SET DEFAULT false")
