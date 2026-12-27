"""Notification: which order events were already notified."""

from alembic import op

revision = "003"
down_revision = "002"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE notification.sent (
            event_id uuid        PRIMARY KEY,
            order_id text        NOT NULL,
            user_id  text        NOT NULL,
            channel  text        NOT NULL,
            sent_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE notification.sent")
