# infra

- `docker-compose.yml` runs the full stack locally: Postgres, MinIO (meal photos), a one-shot `migrate` (database migrations and bucket setup), `api`, the outbox `worker` and `web`.
  ```sh
  docker compose -f infra/docker-compose.yml up --build
  ```
  Host ports default to 5432 (db), 9000 and 9001 (MinIO API and console), 8000 (api) and 3000 (web). If one is taken, override it, for example `MF_DB_PORT=5433 docker compose -f infra/docker-compose.yml up`. `MF_S3_PORT`, `MF_S3_CONSOLE_PORT`, `MF_API_PORT` and `MF_WEB_PORT` work the same way. The MinIO console logs in with `minioadmin` / `minioadmin`.
- `deploy/` holds environment manifests once a hosting target is chosen (see `docs/adr`).
