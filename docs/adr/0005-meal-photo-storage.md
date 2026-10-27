# 0005: Meal photo storage

- Status: accepted; implemented in Phase 2, item 3. Revised 2026-10-27: storage providers (SeaweedFS, Cloudflare R2), two buckets, presigned PUT, background re-encoding.
- Date: 2026-10-27

## Context

Cooks upload meal photos from their phones. Phone photos carry EXIF metadata, often including the GPS position where they were taken: for a home cook, that is their home address (ADR 0003). Uploads are also untrusted files that the server has to parse.

We want to start on free or low-cost services. Production storage is Cloudflare R2: S3-compatible, a free tier of 10 GB-month, 1M writes and 10M reads a month, and no egress fees. Development and CI need no paid service at all.

## Decision

1. **S3-compatible object storage behind one interface.** `app/core/storage.py` (`ObjectStorage`, two `Bucket`s) is the only code that knows about a provider, and it uses plain S3 calls.
   - Locally and in CI this is **SeaweedFS** (Apache-2.0, official image), pinned by tag and digest in `infra/docker-compose.yml` and CI. MinIO no longer publishes official images.
   - In production it is **Cloudflare R2**, configured by environment only (`infra/README.md`).
   - Changing providers is a configuration change plus the one-off bucket setup.
2. **Two buckets with different trust.** We need two because R2 has no bucket policies and its public access is per bucket.
   - `uploads` is private and **untrusted**. Originals land here and expire after a day (lifecycle rule).
   - `media` holds only files the API wrote itself, and is publicly readable.
3. **Browsers upload straight to `uploads` with a presigned PUT**, not through the API. R2 doesn't support presigned POST.
   - The API refuses to sign anything over 5 MB, or of a type other than JPEG, PNG or WebP.
   - It signs the declared `Content-Type` and the exact `Content-Length`, so storage refuses any other type or size. SeaweedFS enforces both (tested in `tests/integration/core/test_s3_storage.py`). We haven't verified that R2 enforces the length; the job's re-check (point 5) covers that case.
   - A CORS rule on `uploads` allows PUT from `MF_CORS_ORIGINS` only.
   - Secret keys never leave the backend: the browser gets the signed URL and public media URLs, nothing else.
4. **Upload keys are `{meal}/{upload_id}`**, so an upload id is bound to its meal and can't be submitted against another one.
5. **A background job re-checks and re-encodes every original** (`catalog.service.process_photo_upload`). It is queued on the outbox when the cook submits the upload, and the worker runs it.
   - It re-checks the stored size (5 MB) and content type, then checks again the size of the bytes it actually read.
   - It opens the bytes with Pillow restricted to the JPEG, PNG and WebP decoders, sniffing the format rather than trusting the type, and refuses anything above 40 megapixels (`app/core/images.py`).
   - It applies the EXIF rotation, then writes a 1600 px WebP and a 400 px thumbnail with no EXIF, ICC profile or comments.
6. **A photo is attached only after its media objects exist.**
   - Until then it is a `pending` row in `meal_photo_uploads`, shown to the cook as processing. Pending photos count towards the five-photo limit.
   - The job writes both media objects first. Then, in one transaction, it adds the key to `meals.photo_keys` and deletes the row.
   - A refused file becomes `failed`, with a reason, until the cook dismisses it.
7. **A listing can't be activated while its meal has a pending photo** (409 `photo_processing`). Failed photos don't block it, because they are never attached.
8. **The original is deleted as soon as the job finishes, success or refusal.** The one-day expiry is only a backstop, for uploads that are never submitted or a job that never runs.
9. **Rows store object keys, never URLs** (`meals.photo_keys`). Responses build URLs from keys with `MF_S3_MEDIA_PUBLIC_BASE_URL`, so the bucket can sit behind a CDN or move without a data migration.
10. **`python -m app.core.storage` prepares storage** and runs with the migrations. It is idempotent.
    - It always applies CORS and the expiry rule to `uploads`.
    - Where we manage buckets (`MF_S3_MANAGE_BUCKETS`: on locally, off on R2), it also creates both buckets and gives `media` a public-read policy. On R2 those are set once in the dashboard.

## Consequences

- No original upload, and none of its metadata, survives past the job that checks it.
- Photos appear a few seconds after upload (the worker's polling interval). The cook's page polls until they do.
- If a job keeps failing for an infrastructure reason, the outbox gives up after its retry limit and the photo stays pending. The cook can dismiss it and upload again.
- Storage is a new piece of infrastructure to back up. Photos can be re-uploaded, so losing them is an inconvenience rather than data loss.
- Costs on R2:
  - A photo and its thumbnail take about 220 KB, so the free 10 GB holds roughly 45,000 photos. Each upload costs about three writes.
  - Beyond the free tier: $0.015 per GB-month, $4.50 per million writes, $0.36 per million reads.
  - Production needs a domain on Cloudflare for public media, because `r2.dev` is rate-limited.
- Signed download links (`Bucket.presign_download`) are available for private files, such as future cook documents.
