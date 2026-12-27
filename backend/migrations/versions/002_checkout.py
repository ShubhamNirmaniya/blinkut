"""Checkout: orders, idempotency records, webhook inbox, outbox."""

from alembic import op

revision = "002"
down_revision = "001"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE checkout.orders (
            id               text        PRIMARY KEY,
            user_id          text        NOT NULL,
            reservation_id   text        NOT NULL,
            amount_minor     bigint      CHECK (amount_minor > 0),
            correlation_id   text        NOT NULL,
            status           text        NOT NULL DEFAULT 'PENDING'
                             CHECK (status IN ('PENDING', 'CONFIRMED', 'FAILED')),
            step             text        NOT NULL DEFAULT 'HOLDING'
                             CHECK (step IN ('HOLDING', 'CHARGING', 'AWAITING_PAYMENT',
                                             'CONFIRMING', 'RELEASING', 'DONE')),
            payment_deadline timestamptz NOT NULL,
            next_action_at   timestamptz NOT NULL,
            attempts         integer     NOT NULL DEFAULT 0,
            refund_due       boolean     NOT NULL DEFAULT false,
            failure_reason   text,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT order_per_reservation UNIQUE (user_id, reservation_id),
            CONSTRAINT final_means_done CHECK ((status = 'PENDING') = (step <> 'DONE'))
        )
        """
    )
    op.execute("CREATE INDEX orders_due ON checkout.orders (next_action_at) WHERE step <> 'DONE'")
    op.execute(
        """
        CREATE TABLE checkout.idempotency_record (
            user_id      text NOT NULL,
            key          text NOT NULL,
            request_hash text NOT NULL,
            order_id     text NOT NULL,
            PRIMARY KEY (user_id, key)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE checkout.webhook_inbox (
            event_id    text        PRIMARY KEY,
            received_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE checkout.outbox (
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
    op.execute("CREATE INDEX outbox_unpublished ON checkout.outbox (id) WHERE published_at IS NULL")


def downgrade() -> None:
    op.execute(
        "DROP TABLE checkout.outbox, checkout.webhook_inbox, "
        "checkout.idempotency_record, checkout.orders"
    )
