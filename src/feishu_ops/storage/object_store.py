import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from feishu_ops.domain.enums import FileType
from feishu_ops.integrations.feishu.client import FeishuClient


@dataclass(frozen=True, slots=True)
class StoredAsset:
    resource_key: str
    file_name: str
    file_type: FileType
    file_hash: str
    object_key: str
    content_type: str | None
    size_bytes: int
    message_id: str = ""
    local_path: str | None = None


class ObjectStore(Protocol):
    def put(self, object_key: str, content: bytes, content_type: str | None) -> None:
        ...


class InMemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str | None]] = {}

    def put(self, object_key: str, content: bytes, content_type: str | None) -> None:
        self.objects[object_key] = (content, content_type)


class FileSystemObjectStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, object_key: str, content: bytes, content_type: str | None) -> None:
        path = self.path_for(object_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def path_for(self, object_key: str) -> Path:
        path = (self.root / object_key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("object key escapes object store root")
        return path


class AssetDownloader:
    def __init__(self, feishu_client: FeishuClient, object_store: ObjectStore) -> None:
        self.feishu_client = feishu_client
        self.object_store = object_store

    async def download(
        self,
        message_id: str,
        resource_key: str,
        resource_type: str,
        file_name: str,
    ) -> StoredAsset:
        response = await self.feishu_client.download_message_resource(
            message_id,
            resource_key,
            resource_type,
        )
        content = response.content
        file_hash = hashlib.sha256(content).hexdigest()
        object_key = f"assets/{file_hash}/{file_name}"
        content_type = response.headers.get("content-type")
        self.object_store.put(object_key, content, content_type)
        local_path = None
        path_for = getattr(self.object_store, "path_for", None)
        if callable(path_for):
            local_path = str(path_for(object_key))
        return StoredAsset(
            resource_key=resource_key,
            file_name=file_name,
            file_type=FileType.from_filename(file_name),
            file_hash=file_hash,
            object_key=object_key,
            content_type=content_type,
            size_bytes=len(content),
            message_id=message_id,
            local_path=local_path,
        )
