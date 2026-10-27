# 0005: Meal photo storage

- Status: accepted; implemented in Phase 2, item 3
- Date: 2026-10-27

## Context

Cooks upload meal photos from their phones. Phone photos carry EXIF metadata, often including the GPS position where they were taken: for a home cook, that is their home address (ADR 0003). Uploads are also untrusted files that the server has to parse.

## Decision

1. **S3-compatible object storage**, behind `app/core/storage.py` (`ObjectStorage`). Locally and in CI this is MinIO. MinIO no longer publishes official images, so we run `pgsty/minio`, a community build, pinned to a release. Production can use any S3 API.
2. **Browsers upload straight to storage** with a presigned POST, not through the API. The POST policy makes storage itself refuse files over 5 MB (`content-length-range`) and any content type other than the JPEG, PNG or WebP type declared when the upload URL was issued.
3. **Uploads land under `uploads/{meal}/{upload_id}`**, which is private and expired by a bucket lifecycle rule after a day. The upload id is bound to its meal, so it can't be finished against another meal.
4. **The API then checks the file and re-encodes it** (`app/core/images.py`):
   - it checks the size again and opens the bytes with Pillow restricted to the JPEG, PNG and WebP decoders, refusing anything above 40 megapixels;
   - it applies the EXIF rotation, then writes a 1600 px WebP and a 400 px thumbnail with no EXIF, ICC profile or comments;
   - it deletes the original whether or not it passed.
5. **Rows store object keys, never URLs** (`meals.photo_keys`). Responses build URLs from keys with `MF_S3_PUBLIC_BASE_URL`, so the bucket can sit behind a CDN or move without a data migration.
6. **Re-encoded photos under `meals/` are publicly readable.** They are food photos meant for everyone, and anonymous reads cache well. Everything else in the bucket needs credentials. `python -m app.core.storage` creates the bucket and applies this policy and the lifecycle rule. It is idempotent and runs with the migrations.

## Consequences

- No original upload, and none of its metadata, survives past the request that checks it.
- Re-encoding runs inside the request, in a worker thread. If upload volume grows, move it to the job queue and show the photo as "processing" meanwhile.
- Storage is a new piece of infrastructure to back up. Photos can be re-uploaded, so losing them is an inconvenience rather than data loss.
