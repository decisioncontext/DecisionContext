## What changes, and why

## How you checked it

- [ ] Backend tests pass (`cd backend && .venv/bin/pytest -q tests/`)
- [ ] Type check passes (`cd frontend && npx tsc --noEmit`)
- [ ] New reads, writes and broadcasts check node access
- [ ] `models.py`, the migration and `backend/db/schema.postgres.sql` agree, if the database changed
- [ ] `CHANGELOG.md` and docs are updated, if users will notice
