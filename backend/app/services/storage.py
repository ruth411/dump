"""Where photo files live: S3 in production, MinIO locally (TASK-6)."""

from typing import Any, Protocol

import boto3

from app.config import StorageSettings

# S3 accepts at most this many keys in one delete call.
DELETE_BATCH = 1000


class PhotoStorage(Protocol):
    """Blocking calls; async code runs them in a thread."""

    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, keys: list[str]) -> None:
        """Delete the keys; keys that don't exist are ignored."""


class S3Storage:
    """Every object is encrypted at rest with AES-256 (TASK-42)."""

    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    @classmethod
    def from_settings(cls, settings: StorageSettings) -> "S3Storage":
        client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key.get_secret_value(),
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        )
        return cls(client, settings.s3_bucket)

    def ensure_bucket(self) -> None:
        """Create the bucket if it's missing; for local MinIO setup."""
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except self._client.exceptions.ClientError:
            self._client.create_bucket(Bucket=self._bucket)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            ServerSideEncryption="AES256",
        )

    def get(self, key: str) -> bytes:
        reply = self._client.get_object(Bucket=self._bucket, Key=key)
        return reply["Body"].read()

    def delete(self, keys: list[str]) -> None:
        for start in range(0, len(keys), DELETE_BATCH):
            batch = keys[start : start + DELETE_BATCH]
            reply = self._client.delete_objects(
                Bucket=self._bucket,
                Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True},
            )
            if reply.get("Errors"):
                raise RuntimeError(f"Could not delete {len(reply['Errors'])} files")


if __name__ == "__main__":
    # docker compose run --rm api python -m app.services.storage
    S3Storage.from_settings(StorageSettings()).ensure_bucket()
