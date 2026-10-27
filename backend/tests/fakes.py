"""Test doubles for infrastructure the app reaches over the network."""

from dataclasses import dataclass

from app.core.storage import PresignedUpload


@dataclass(frozen=True)
class Presigned:
    key: str
    content_type: str
    max_bytes: int


class MemoryStorage:
    """Object storage in a dict.

    `presign_upload` only records the policy it was asked for; tests then call `upload` to
    play the browser. `upload` ignores the policy on purpose, like a client that bypasses it,
    so the server-side checks are what's under test. (The policy itself is tested against
    real MinIO in tests/integration/core/test_s3_storage.py.)
    """

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.presigned: list[Presigned] = []

    def presign_upload(
        self, key: str, *, content_type: str, max_bytes: int, expires_in: int
    ) -> PresignedUpload:
        self.presigned.append(Presigned(key, content_type, max_bytes))
        return PresignedUpload(
            url="https://storage.test/media", fields={"key": key, "Content-Type": content_type}
        )

    def upload(self, key: str, data: bytes, content_type: str = "image/png") -> None:
        self.objects[key] = (data, content_type)

    async def size(self, key: str) -> int | None:
        found = self.objects.get(key)
        return len(found[0]) if found else None

    async def get(self, key: str) -> bytes:
        return self.objects[key][0]

    async def put(self, key: str, data: bytes, *, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    def public_url(self, key: str) -> str:
        return f"https://media.test/{key}"
