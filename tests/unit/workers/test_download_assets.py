import hashlib

import httpx
import pytest

from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.integrations.feishu.auth import TenantTokenProvider
from feishu_ops.storage.object_store import AssetDownloader, InMemoryObjectStore


@pytest.mark.asyncio
async def test_resource_download_uses_file_or_image_type() -> None:
    requested_types: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requested_types.append(request.url.params["type"])
        return httpx.Response(200, content=b"file-data", request=request)

    http_client = httpx.AsyncClient(
        base_url="https://open.feishu.cn",
        transport=httpx.MockTransport(handler),
    )
    token_provider = TenantTokenProvider.__new__(TenantTokenProvider)

    async def get_token() -> str:
        return "token-1"

    token_provider.get_token = get_token  # type: ignore[method-assign]
    client = FeishuClient(token_provider, client=http_client)
    object_store = InMemoryObjectStore()
    downloader = AssetDownloader(client, object_store)

    file_asset = await downloader.download("message-1", "file-key", "file", "report.xlsx")
    image_asset = await downloader.download("message-2", "image-key", "image", "screenshot.png")

    assert requested_types == ["file", "image"]
    assert file_asset.file_hash == hashlib.sha256(b"file-data").hexdigest()
    assert image_asset.file_name == "screenshot.png"
    await http_client.aclose()
