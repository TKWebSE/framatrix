"""Explicit local project areas; no automatic migration of legacy projects."""

import os
import stat
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PureWindowsPath
from uuid import uuid4

from . import export_path, storage
from .model import require

MARKER = ".fmx-managed"
SIGNATURE = b"FRAMATRIX managed project v1\n"
FILE = "project.fmx"
FOLDERS = ("assets", "assets/images", "assets/audio", "assets/video", "exports")
KINDS = {"image": "images", "audio": "audio", "video": "video"}


def initial_folder():
    return export_path.initial_folder()


def initial_name():
    return datetime.now().strftime("Project-%Y%m%d-%H%M%S")


def valid_name(name):
    require(
        isinstance(name, str)
        and 0 < len(name) <= 80
        and name not in (".", "..")
        and not name.endswith((" ", "."))
        and not any(ord(c) < 32 or c in '<>:"/\\\\|?*' for c in name)
        and not PureWindowsPath(name).is_reserved(),
        "プロジェクト名に使えない文字があります。80文字以内の名前を指定してください。",
    )
    return name


def _directory(path):
    path = storage.local(path)
    require(path.is_dir(), "プロジェクトの管理フォルダが見つかりません。")
    return path.lstat()


def create(parent, name, project):
    """Create a new directory and file exclusively; never modify an existing folder."""
    parent = storage.local(parent)
    owner = _directory(parent)
    name = valid_name(name)
    require(export_path.accessible(parent, writing=True), "作成先の書き込み権限を確認してください。")
    for index in range(1, 1000):
        root = storage.check_path(parent / (name if index == 1 else f"{name}-{index:03d}"))
        require(os.path.samestat(owner, _directory(parent)), "選択したフォルダが変更されました。")
        try:
            root.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise ValueError("同名のフォルダが多すぎます。別の名前を指定してください。")
    identity = _directory(root)

    def check():
        require(os.path.samestat(identity, _directory(root)), "プロジェクトフォルダが変更されました。")

    for sub in FOLDERS:
        check()
        path = storage.local(root / sub)
        path.mkdir()
    check()
    path = root / FILE
    revision = storage.save(project, path)
    check()
    # The marker is committed last. A failed creation never marks an incomplete
    # directory as managed and never removes anything the user might have put there.
    with storage.local(root / MARKER).open("xb") as stream:
        stream.write(SIGNATURE)
        stream.flush()
        os.fsync(stream.fileno())
    return path, revision


@dataclass(frozen=True)
class Area:
    root: Path
    owner: os.stat_result

    def check(self):
        require(
            os.path.samestat(self.owner, _directory(self.root)),
            "プロジェクトフォルダが変更されました。開き直してください。",
        )

    def directory(self, sub):
        self.check()
        require(sub in FOLDERS)
        path = storage.local(self.root / sub)
        _directory(path)
        return path

    def guard(self, path, owner):
        self.check()
        path = storage.local(path)
        require(
            path.parent in {self.root / "assets" / sub for sub in KINDS.values()},
            "管理対象の素材フォルダを指定してください。",
        )
        require(
            os.path.samestat(owner, _directory(path.parent)),
            "素材フォルダが変更されました。開き直してください。",
        )

    def new_file(self, kind, extension, stem):
        folder = self.directory(f"assets/{KINDS[kind]}")
        owner = _directory(folder)
        # UUID + existing no-overwrite storage transaction handle independent editors.
        require(extension in storage.MEDIA)
        stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem[:48]) or kind
        path = storage.local(folder / f"{stem}_{uuid4().hex[:16]}{extension}")
        self.guard(path, owner)
        return path, owner


def for_project(path):
    if path is None or Path(path).name != FILE:
        return None  # Existing standalone projects keep their old save behavior.
    root = storage.local(Path(path).parent)
    marker = storage.local(root / MARKER)
    try:
        info = marker.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode), "プロジェクト管理情報が不正です。")
    with marker.open("rb") as stream:
        require(stream.read(len(SIGNATURE) + 1) == SIGNATURE, "プロジェクト管理情報が不正です。")
    return Area(root, _directory(root))


def copy_asset(area, project, asset, stop):
    """Copy a confirmed import into the area; the source is never modified."""
    from . import media
    from .render import Cancelled

    source = storage.local(asset.path)
    folder = area.directory(f"assets/{KINDS[asset.kind]}")
    if source.parent == folder:
        return asset
    path, owner = area.new_file(asset.kind, source.suffix.lower(), source.stem)
    before = source.stat()
    require(stat.S_ISREG(before.st_mode), "通常のファイルを選んでください。")
    area.guard(path, owner)
    with storage.output(project, path, path.suffix, False) as partial:
        with source.open("rb") as src, storage.scratch_writer(partial) as dst:
            storage.unchanged(before, os.fstat(src.fileno()))
            written = 0
            while block := src.read(1024 * 1024):
                written += len(block)
                require(written <= before.st_size, "コピー中に元のファイルが変更されました。")
                if stop.is_set():
                    raise Cancelled()
                dst.write(block)
            require(written == before.st_size, "コピー中に元のファイルが変更されました。")
            storage.unchanged(before, os.fstat(src.fileno()))
            dst.flush()
            os.fsync(dst.fileno())
        storage.unchanged(before, storage.local(source).stat())
        if stop.is_set():
            raise Cancelled()
        # Verify the exact bytes that will be published. A source that changed
        # between the original probe and the copy cannot leave stale metadata.
        verified = media.probe(partial)
        require(verified.kind == asset.kind, "コピー中に元の素材が変更されました。")
        if asset.image_digest:
            require(storage.image_digest(partial) == asset.image_digest, "画像の内容が変更されました。")
        area.guard(path, owner)
        if stop.is_set():
            raise Cancelled()
    return replace(verified, path=str(path), credit=asset.credit, image_digest=asset.image_digest)
