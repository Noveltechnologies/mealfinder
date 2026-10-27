"""Test doubles for infrastructure the app reaches over the network."""

from dataclasses import dataclass

from app.core.storage import ObjectInfo, PresignedUpload


@dataclass(frozen=True)
class Presigned:
    key: str
    content_type: str
    size: int


class MemoryBucket:
    """One bucket in a dict.

    `presign_upload` only records what it was asked to sign; tests then call `upload` to play
    the browser. `upload` ignores the signature on purpose, like a client that got around it,
    so the server-side checks are what's under test. (Signature enforcement itself is tested
    against a real server in tests/integration/core/test_s3_storage.py.)
    """

    def __init__(self, name: str, public_base_url: str | None = None) -> None:
        self.name = name
        self._public_base = public_base_url
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.presigned: list[Presigned] = []

    def presign_upload(
        self, key: str, *, content_type: str, size: int, expires_in: int
    ) -> PresignedUpload:
        self.presigned.append(Presigned(key, content_type, size))
        return PresignedUpload(
            url=f"https://storage.test/{self.name}/{key}?signed",
            method="PUT",
            headers={"Content-Type": content_type},
        )

    def presign_download(self, key: str, *, expires_in: int) -> str:
        return f"https://storage.test/{self.name}/{key}?signed-get"

    def upload(self, key: str, data: bytes, content_type: str = "image/png") -> None:
        self.objects[key] = (data, content_type)

    async def info(self, key: str) -> ObjectInfo | None:
        found = self.objects.get(key)
        return ObjectInfo(size=len(found[0]), content_type=found[1]) if found else None

    async def get(self, key: str) -> bytes:
        return self.objects[key][0]

    async def put(self, key: str, data: bytes, *, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    def public_url(self, key: str) -> str:
        if self._public_base is None:
            raise RuntimeError(f"bucket {self.name} is private")
        return f"{self._public_base}/{key}"


class MemoryStorage:
    def __init__(self) -> None:
        self.uploads = MemoryBucket("uploads")
        self.media = MemoryBucket("media", "https://media.test")
