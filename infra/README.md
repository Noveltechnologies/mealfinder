# infra

- `docker-compose.yml` runs the full stack locally: Postgres, SeaweedFS (S3-compatible storage for meal photos), a one-shot `migrate` (database migrations and bucket setup), `api`, the outbox `worker` (which also re-encodes photos) and `web`. No paid service is needed.
  ```sh
  docker compose -f infra/docker-compose.yml up --build
  ```
  Host ports default to 5432 (db), 8333 (storage), 8000 (api) and 3000 (web). If one is taken, override it, for example `MF_DB_PORT=5433 docker compose -f infra/docker-compose.yml up`. `MF_S3_PORT`, `MF_API_PORT` and `MF_WEB_PORT` work the same way. The storage dev keys are in `seaweedfs/s3.json`.
- `seaweedfs/` holds the storage config, and `run-test.sh`, which starts a throwaway SeaweedFS for the storage tests: `MF_TEST_S3_ENDPOINT_URL=http://localhost:8333 uv run pytest tests/integration/core`.
- `deploy/` holds environment manifests once a hosting target is chosen (see `docs/adr`).

## Object storage in production: Cloudflare R2

The backend speaks plain S3 (ADR 0005), so R2 is configuration only. Nothing is billed within the free tier: 10 GB-month of storage, 1M writes and 10M reads a month, and no egress fees. Cloudflare may still ask for a payment method to enable R2.

1. Create two buckets: `mealfinder-uploads` (private) and `mealfinder-media`.
2. Make **only** `mealfinder-media` public, on a custom domain in the same Cloudflare account (for example `media.example.com`). The `r2.dev` URL is rate-limited and meant for development. R2 has no bucket policies and its public access is per bucket, which is why uploads and media are separate buckets.
3. Create an R2 API token with Object Read & Write on just those two buckets. Such a token can't create buckets, which is why `MF_S3_MANAGE_BUCKETS=false`.
4. Set the backend environment as in `backend/.env.example`:
   - `MF_S3_ENDPOINT_URL` and `MF_S3_PUBLIC_ENDPOINT_URL`: `https://<account-id>.r2.cloudflarestorage.com`
   - `MF_S3_REGION=auto`
   - `MF_S3_ACCESS_KEY` and `MF_S3_SECRET_KEY`: the token's keys
   - `MF_S3_UPLOADS_BUCKET` and `MF_S3_MEDIA_BUCKET`: the two bucket names
   - `MF_S3_MEDIA_PUBLIC_BASE_URL`: `https://media.example.com`
   - `MF_S3_MANAGE_BUCKETS=false`
   - `MF_CORS_ORIGINS` must list the web app's origin.
5. Run `python -m app.core.storage` (the `migrate` step does this). On R2 it applies the uploads bucket's CORS rule, which allows PUT from `MF_CORS_ORIGINS` only, and its one-day expiry.

Limitations:
- R2 doesn't support presigned POST, so uploads are presigned PUTs signed for the exact type and length. The re-encode job checks both again anyway.
- A deleted photo can stay in Cloudflare's cache until the cache entry expires.
