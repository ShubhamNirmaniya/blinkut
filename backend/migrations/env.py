"""Creates one schema and one login role per service, then runs the migrations.

Needs MIGRATION_DATABASE_URL (an owner account) and <SERVICE>_DB_PASSWORD for each service.
"""

import asyncio
import os

from alembic import context
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import create_async_engine

SERVICES = ("inventory", "checkout", "notification")


def _create_schemas_and_roles(connection: Connection) -> None:
    for service in SERVICES:
        role = f"{service}_app"
        password = os.environ[f"{service.upper()}_DB_PASSWORD"]
        exists = connection.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}
        ).scalar()
        # Role statements cannot take bind parameters; the server quotes the values.
        statement = connection.execute(
            text("SELECT format(:template, CAST(:role AS text), CAST(:password AS text))"),
            {
                "template": f"{'ALTER' if exists else 'CREATE'} ROLE %I LOGIN PASSWORD %L",
                "role": role,
                "password": password,
            },
        ).scalar_one()
        connection.exec_driver_sql(statement)
        connection.exec_driver_sql(f"CREATE SCHEMA IF NOT EXISTS {service}")
        connection.exec_driver_sql(f"GRANT USAGE ON SCHEMA {service} TO {role}")
        connection.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA {service} "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}"
        )
        connection.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA {service} "
            f"GRANT USAGE, SELECT ON SEQUENCES TO {role}"
        )


def _run(connection: Connection) -> None:
    context.configure(connection=connection)
    with context.begin_transaction():
        _create_schemas_and_roles(connection)
        context.run_migrations()


async def _main() -> None:
    engine = create_async_engine(os.environ["MIGRATION_DATABASE_URL"])
    async with engine.connect() as connection:
        await connection.run_sync(_run)
        await connection.commit()
    await engine.dispose()


asyncio.run(_main())
