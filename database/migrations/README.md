# Database migrations

Milestone 2 introduces Alembic and the first persistent data-domain model. Apply it with
`uv run quant-db upgrade` after PostgreSQL is healthy; inspect the active revision with
`uv run quant-db current`.

Migration rules:

- Never edit a migration that has been applied outside a disposable local database.
- Use forward-only corrective migrations for shared environments.
- Schema migrations and their application code must be deployable in a compatible order.
- PostgreSQL account, order and fill data must use fixed-point `NUMERIC`, not floating-point columns.
