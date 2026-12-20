import base64
import csv
from collections.abc import Iterable, Sequence
from io import BytesIO, StringIO
from itertools import islice
from pathlib import PurePath
from zipfile import ZipFile

from openpyxl import load_workbook  # type: ignore[import-untyped]
from pydantic import BaseModel, Field


MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024
MAX_PREVIEW_ROWS = 25


def csv_text(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("gb18030")


class TablePreview(BaseModel):
    name: str
    rows: list[list[str]]
    truncated: bool


class AttachmentInput(BaseModel):
    tables: list[TablePreview] = Field(default_factory=list)
    image: str | None = None
    mime_type: str | None = None


def prepare_attachment(file_name: str, content: bytes, image: bool) -> AttachmentInput:
    if not content or len(content) > MAX_ATTACHMENT_BYTES:
        raise ValueError("附件为空或超过 8 MB")
    suffix = PurePath(file_name).suffix.lower()
    if image or suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            mime_type = "image/png"
        elif content.startswith(b"\xff\xd8\xff"):
            mime_type = "image/jpeg"
        elif content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            mime_type = "image/webp"
        else:
            raise ValueError("图片格式无法识别")
        return AttachmentInput(image=base64.b64encode(content).decode("ascii"), mime_type=mime_type)
    if suffix == ".csv":
        return AttachmentInput(
            tables=[_preview("CSV", csv.reader(StringIO(csv_text(content), newline="")))],
        )
    if suffix == ".xlsx":
        with ZipFile(BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 32 * 1024 * 1024:
                raise ValueError("工作簿解压后超过 32 MB")
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        try:
            tables = [
                _preview(sheet.title, sheet.iter_rows(max_col=48, values_only=True))
                for sheet in workbook.worksheets[:4]
            ]
        finally:
            workbook.close()
        return AttachmentInput(tables=tables)
    raise ValueError("请上传 CSV、XLSX 或图片")


def _preview(name: str, rows: Iterable[Sequence[object]]) -> TablePreview:
    sampled = [
        [str(value)[:128] if value is not None else "" for value in row[:48]]
        for row in islice(rows, MAX_PREVIEW_ROWS + 1)
    ]
    return TablePreview(
        name=name,
        rows=sampled[:MAX_PREVIEW_ROWS],
        truncated=len(sampled) > MAX_PREVIEW_ROWS,
    )
