"""Inventory: stock, reservation, outbox."""

from alembic import op

revision = "001"
down_revision = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE inventory.stock (
            store_id   text    NOT NULL,
            product_id text    NOT NULL,
            name       text    NOT NULL,
            is_flash   boolean NOT NULL DEFAULT false,
            total      integer NOT NULL CHECK (total >= 0),
            held       integer NOT NULL DEFAULT 0 CHECK (held >= 0),
            sold       integer NOT NULL DEFAULT 0 CHECK (sold >= 0),
            version    bigint  NOT NULL DEFAULT 1,
            PRIMARY KEY (store_id, product_id),
            CONSTRAINT stock_no_oversell CHECK (held + sold <= total)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE inventory.reservation (
            id         text        PRIMARY KEY,
            store_id   text        NOT NULL,
            product_id text        NOT NULL,
            user_id    text        NOT NULL,
            qty        integer     NOT NULL CHECK (qty > 0),
            status     text        NOT NULL DEFAULT 'HELD'
                       CHECK (status IN ('HELD', 'CONFIRMED', 'RELEASED', 'EXPIRED')),
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (store_id, product_id) REFERENCES inventory.stock
        )
        """
    )
    op.execute(
        "CREATE INDEX reservation_due ON inventory.reservation (expires_at) WHERE status = 'HELD'"
    )
    op.execute("CREATE INDEX reservation_stock ON inventory.reservation (store_id, product_id)")
    op.execute(
        """
        CREATE TABLE inventory.outbox (
            id             bigserial   PRIMARY KEY,
            event_id       uuid        NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            type           text        NOT NULL,
            group_key      text        NOT NULL,
            payload        jsonb       NOT NULL,
            correlation_id text        NOT NULL,
            created_at     timestamptz NOT NULL DEFAULT now(),
            published_at   timestamptz
        )
        """
    )
    op.execute(
        "CREATE INDEX outbox_unpublished ON inventory.outbox (id) WHERE published_at IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP TABLE inventory.outbox, inventory.reservation, inventory.stock")
