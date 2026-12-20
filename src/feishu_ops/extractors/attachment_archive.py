from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
from stat import S_IFLNK, S_IFMT
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from feishu_ops.extractors.attachment_input import MAX_ATTACHMENT_BYTES

MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_EXPANDED_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_FILES = 60
ATTACHMENT_EXTENSIONS = {".csv", ".xlsx", ".png", ".jpg", ".jpeg", ".webp"}


class ArchiveError(ValueError):
    """A folder archive cannot be read within the attachment limits."""


@dataclass(frozen=True, slots=True)
class ArchiveMember:
    path: PurePosixPath
    content: bytes


def read_attachment_archive(content: bytes) -> tuple[list[ArchiveMember], int]:
    if len(content) > MAX_ARCHIVE_BYTES:
        raise ArchiveError("ZIP 大于 32 MB，请拆成多个 ZIP 上传。")
    members: list[ArchiveMember] = []
    skipped = 0
    seen: set[PurePosixPath] = set()
    try:
        with ZipFile(BytesIO(content), metadata_encoding="gb18030") as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ARCHIVE_FILES * 2 or sum(
                not item.is_dir() for item in entries
            ) > MAX_ARCHIVE_FILES:
                raise ArchiveError("一个 ZIP 最多接收 60 个文件，请拆包后上传。")
            if sum(item.file_size for item in entries) > MAX_EXPANDED_BYTES:
                raise ArchiveError("ZIP 解压后大于 64 MB，请拆包后上传。")
            for item in entries:
                name = item.filename.replace("\\", "/")
                path = PurePosixPath(name)
                if (
                    path.is_absolute() or ".." in path.parts or ":" in name
                    or S_IFMT(item.external_attr >> 16) == S_IFLNK
                ):
                    raise ArchiveError("ZIP 包含无效路径，请重新压缩原始文件夹。")
                if item.is_dir():
                    continue
                if path in seen:
                    raise ArchiveError("ZIP 内有同路径的重复文件，请重新压缩。")
                seen.add(path)
                if (
                    path.suffix.lower() not in ATTACHMENT_EXTENSIONS
                    or "__MACOSX" in path.parts or path.name.startswith("._")
                ):
                    skipped += 1
                    continue
                if item.file_size > MAX_ATTACHMENT_BYTES:
                    raise ArchiveError("ZIP 内有文件大于 8 MB，请缩小后重新上传。")
                if item.flag_bits & 1:
                    raise ArchiveError("请上传无需密码即可打开的 ZIP。")
                with archive.open(item) as stream:
                    data = stream.read(MAX_ATTACHMENT_BYTES + 1)
                if len(data) != item.file_size:
                    raise ArchiveError("ZIP 内有文件损坏，请重新压缩后上传。")
                members.append(ArchiveMember(path, data))
    except (BadZipFile, NotImplementedError, UnicodeError, OSError, EOFError, CompressionError) as exc:
        raise ArchiveError("无法读取 ZIP，请用系统压缩功能重新打包。") from exc
    if not members:
        raise ArchiveError("ZIP 里没有可读的 CSV、XLSX、PNG、JPG 或 WebP 文件。")
    return members, skipped
