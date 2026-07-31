# Database migrations

Milestone 1 only provisions PostgreSQL and the non-superuser application role. Versioned application tables and a migration tool are introduced with the first persistent domain model.

Migration rules:

- Never edit a migration that has been applied outside a disposable local database.
- Use forward-only corrective migrations for shared environments.
- Schema migrations and their application code must be deployable in a compatible order.
- PostgreSQL account, order and fill data must use fixed-point `NUMERIC`, not floating-point columns.
