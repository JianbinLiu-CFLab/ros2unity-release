from __future__ import annotations

from contextlib import contextmanager
import io
import os
from pathlib import Path
import re
import stat
import xml.etree.ElementTree as ET
import zipfile


MAX_ARCHIVE_BYTES = 256 * 1024**2
MAX_CENTRAL_DIRECTORY_BYTES = 4 * 1024**2
MAX_EXPANDED_BYTES = 512 * 1024**2
MAX_MEMBER_BYTES = 96 * 1024**2
MAX_METADATA_BYTES = 256 * 1024
MAX_MEMBERS = 10_000
MAX_PATH_DEPTH = 24
MAX_RATIO = 256
BLOCK_BYTES = 1024**2
ASSET_ROOT = "Ros2ForUnity"
PACKAGE_ROOTS = {ASSET_ROOT, "StreamingAssets"}
STREAMING_ASSET_INDEXES = (
    f"StreamingAssets/{ASSET_ROOT}/share/ament_index/resource_index/packages/rmw_implementation",
    f"StreamingAssets/{ASSET_ROOT}/share/ament_index/resource_index/rmw_typesupport/rmw_fastrtps_cpp",
)
INVALID_COMPONENT = re.compile(r'[<>:"\\|?*~\x00-\x1f\x7f]')
DEVICE_NAME = re.compile(r"CON(?:IN\$|OUT\$)?|PRN|AUX|NUL|(?:COM|LPT)[0-9]")


def check_archive_index(stream) -> None:
    if stream.seek(0, os.SEEK_END) > MAX_ARCHIVE_BYTES:
        raise zipfile.BadZipFile("ZIP exceeds the archive size limit.")

    end_record = zipfile._EndRecData(stream)
    if end_record is None:
        raise zipfile.BadZipFile("ZIP is missing its central directory.")
    _, disk, start_disk, disk_count, count, directory_size, *_ = end_record
    if disk or start_disk or disk_count != count:
        raise zipfile.BadZipFile("Split ZIP archives are unsupported.")
    if count > MAX_MEMBERS or not 0 <= directory_size <= MAX_CENTRAL_DIRECTORY_BYTES:
        raise zipfile.BadZipFile("ZIP exceeds the central directory limit.")


def member_parts(entry: zipfile.ZipInfo) -> list[str]:
    name = entry.orig_filename
    parts = name.removesuffix("/").split("/")
    if len(name) > 512 or len(parts) > MAX_PATH_DEPTH or not name.isascii() or name != entry.filename:
        raise zipfile.BadZipFile(f"Invalid ZIP member name: {name!r}")
    if parts[0] not in PACKAGE_ROOTS or (len(parts) == 1 and not entry.is_dir()):
        raise zipfile.BadZipFile(f"ZIP member is outside the package roots: {name!r}")
    for part in parts:
        base = part.split(".", 1)[0].rstrip(" ").upper()
        if (
            not part or len(part) > 255 or part.endswith((" ", "."))
            or INVALID_COMPONENT.search(part) or DEVICE_NAME.fullmatch(base)
        ):
            raise zipfile.BadZipFile(f"Invalid Windows ZIP member name: {name!r}")
    return parts


def checked_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    members = {}
    paths = {}
    expanded_bytes = 0
    entries = archive.infolist()
    if len(entries) > MAX_MEMBERS:
        raise zipfile.BadZipFile("ZIP exceeds the member count limit.")

    for entry in entries:
        name = entry.filename
        parts = member_parts(entry)
        entry_type = stat.S_IFMT(entry.external_attr >> 16)
        expected_type = stat.S_IFDIR if entry.is_dir() else stat.S_IFREG
        if entry_type not in (0, expected_type) or (entry.is_dir() and entry.file_size):
            raise zipfile.BadZipFile(f"Unsupported ZIP member type: {name!r}")
        if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise zipfile.BadZipFile(f"Unsupported ZIP compression or encryption: {name!r}")
        expanded_bytes += entry.file_size
        if (
            entry.file_size > MAX_MEMBER_BYTES or expanded_bytes > MAX_EXPANDED_BYTES
            or entry.file_size > MAX_RATIO * entry.compress_size
        ):
            raise zipfile.BadZipFile(f"ZIP exceeds the decompression limits at {name!r}.")

        if name in members:
            raise zipfile.BadZipFile(f"ZIP path collision at {name!r}.")
        members[name] = entry
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            path = (prefix, depth < len(parts) or entry.is_dir())
            if paths.setdefault(prefix.lower(), path) != path:
                raise zipfile.BadZipFile(f"ZIP path collision at {name!r}.")
            if len(paths) > 2 * MAX_MEMBERS:
                raise zipfile.BadZipFile("ZIP exceeds the file and directory count limit.")
    return members


class ArchiveStream(io.BufferedReader):
    def read(self, size: int = -1) -> bytes:
        if size > MAX_CENTRAL_DIRECTORY_BYTES:
            raise zipfile.BadZipFile("ZIP exceeds the central directory read limit.")
        data = super().read(size if size >= 0 else MAX_CENTRAL_DIRECTORY_BYTES + 1)
        if len(data) > MAX_CENTRAL_DIRECTORY_BYTES:
            raise zipfile.BadZipFile("ZIP exceeds the central directory read limit.")
        return data


@contextmanager
def checked_zip(path: Path):
    with ArchiveStream(path.open("rb", buffering=0)) as stream:
        check_archive_index(stream)
        with zipfile.ZipFile(stream) as archive:
            yield archive, checked_members(archive)


def require_streaming_asset_indexes(members: dict[str, zipfile.ZipInfo]) -> None:
    missing = [name for name in STREAMING_ASSET_INDEXES if name not in members or members[name].is_dir()]
    if missing:
        raise RuntimeError("Missing StreamingAssets resource indexes: " + ", ".join(missing))


def file_blocks(path: Path, limit: int = MAX_ARCHIVE_BYTES):
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(BLOCK_BYTES), b""):
            limit -= len(block)
            if limit < 0:
                raise RuntimeError(f"File exceeds the size limit: {path}")
            yield block


def member_blocks(archive: zipfile.ZipFile, entry: zipfile.ZipInfo):
    remaining = entry.file_size
    with archive.open(entry) as stream:
        for block in iter(lambda: stream.read(BLOCK_BYTES), b""):
            remaining -= len(block)
            if remaining < 0:
                break
            yield block
    if remaining != 0:
        raise zipfile.BadZipFile(f"ZIP member size mismatch: {entry.filename!r}")


class MetadataTreeBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ET.ParseError("ZIP metadata must not contain a document type declaration.")


def read_metadata(archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> ET.Element:
    if entry.file_size > MAX_METADATA_BYTES:
        raise zipfile.BadZipFile(f"ZIP metadata exceeds the size limit: {entry.filename!r}")
    data = b"".join(member_blocks(archive, entry))
    return ET.fromstring(data, parser=ET.XMLParser(target=MetadataTreeBuilder()))


def extract_members(archive: zipfile.ZipFile, members: dict[str, zipfile.ZipInfo], destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    attrs = getattr(destination.lstat(), "st_file_attributes", 0)
    if destination.is_symlink() or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT or any(destination.iterdir()):
        raise RuntimeError(f"ZIP extraction requires an empty, ordinary directory: {destination}")
    for name, entry in members.items():
        target = destination.joinpath(*name.removesuffix("/").split("/"))
        if entry.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            for block in member_blocks(archive, entry):
                output.write(block)
