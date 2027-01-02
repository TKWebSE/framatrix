"""Explicit local project areas; no automatic migration of legacy projects."""

import os
import re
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


def dialog_start(path=None, *, writing):
    """Use the current valid project folder, otherwise the OS Videos folder."""
    if path is not None:
        try:
            folder = storage.local(Path(path).parent)
            if export_path.accessible(folder, writing=writing):
                return folder
        except (OSError, ValueError):
            pass
    return export_path.initial_folder() if writing else export_path.initial_folder(writing=False)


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


def _read_marker(root):
    marker = storage.local(root / MARKER)
    info = marker.lstat()
    require(stat.S_ISREG(info.st_mode), "プロジェクト管理情報が不正です。")
    with marker.open("rb") as stream:
        storage.unchanged(info, os.fstat(stream.fileno()))
        data = stream.read(len(SIGNATURE) + 34)
        require(
            data.startswith(SIGNATURE)
            and re.fullmatch(rb"[0-9a-f]{32}\n", data[len(SIGNATURE) :]) is not None,
            "プロジェクト管理情報が不正です。",
        )
        storage.unchanged(info, os.fstat(stream.fileno()))
    storage.unchanged(info, storage.local(marker).lstat())
    return info, data


def create(parent, name, project, *, with_area=False):
    """Create a new directory and file exclusively; never modify an existing folder."""
    parent = storage.local(parent)
    owner = _directory(parent)
    name = valid_name(name)
    require(export_path.accessible(parent, writing=True), "作成先の書き込み権限を確認してください。")

    def parent_check():
        require(os.path.samestat(owner, _directory(parent)), "選択したフォルダが変更されました。")

    for index in range(1, 1000):
        root = storage.check_path(parent / (name if index == 1 else f"{name}-{index:03d}"))
        parent_check()
        try:
            root.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise ValueError("同名のフォルダが多すぎます。別の名前を指定してください。")
    parent_check()
    identity = _directory(root)
    dirs = []

    def check():
        parent_check()
        require(os.path.samestat(identity, _directory(root)), "プロジェクトフォルダが変更されました。")
        for sub, before in dirs:
            require(os.path.samestat(before, _directory(root / sub)), "素材フォルダが変更されました。")
        parent_check()

    for sub in FOLDERS:
        check()
        path = storage.local(root / sub)
        path.mkdir()
        dirs.append((sub, _directory(path)))
        check()
    path = root / FILE
    revision = storage.save(project, path, guard=check)
    check()
    # The marker is committed last. Its unique ID plus file identity is pinned.
    token = SIGNATURE + uuid4().hex.encode("ascii") + b"\n"
    with storage.local(root / MARKER).open("xb") as stream:
        info = os.fstat(stream.fileno())
        check()
        stream.write(token)
        stream.flush()
        os.fsync(stream.fileno())
        check()
    check()
    marker, data = _read_marker(root)
    require(os.path.samestat(info, marker) and data == token, "プロジェクト管理情報が変更されました。")
    area = Area(root, identity, marker, token, tuple(dirs))
    area.check()
    check()
    current = storage.project_revision(path)
    storage.unchanged(revision.stat, current.stat)
    require(current.digest == revision.digest, "プロジェクトが変更されました。")
    check()
    area.check()
    return (path, revision, area) if with_area else (path, revision)


@dataclass(frozen=True)
class Area:
    root: Path
    owner: os.stat_result
    marker: os.stat_result
    token: bytes
    dirs: tuple[tuple[str, os.stat_result], ...]

    def check(self):
        message = "プロジェクトの管理フォルダが変更されました。元の状態に戻すか開き直してください。"
        try:
            require(os.path.samestat(self.owner, _directory(self.root)), message)
            marker, token = _read_marker(self.root)
            storage.unchanged(self.marker, marker)
            require(token == self.token, message)
            for sub, owner in self.dirs:
                require(os.path.samestat(owner, _directory(self.root / sub)), message)
            require(os.path.samestat(self.owner, _directory(self.root)), message)
        except (OSError, ValueError) as error:
            raise ValueError(message) from error

    def directory(self, sub):
        self.check()
        require(sub in FOLDERS)
        return storage.local(self.root / sub)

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
        sub = f"assets/{KINDS[kind]}"
        folder = self.directory(sub)
        owner = dict(self.dirs)[sub]
        # UUID + existing no-overwrite storage transaction handle independent editors.
        require(extension in storage.MEDIA)
        stem = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem[:48]) or kind
        path = storage.local(folder / f"{stem}_{uuid4().hex[:16]}{extension}")
        self.guard(path, owner)
        return path, owner


def _is_project_file(path):
    name = Path(path).name
    return name == FILE or (os.name == "nt" and name.casefold() == FILE)


def for_project(path):
    """Pin only when opening/creating a project, never while acting on an open edit."""
    if path is None or not _is_project_file(path):
        return None  # Existing standalone projects keep their old save behavior.
    root = storage.local(Path(path).parent)
    owner = _directory(root)
    try:
        storage.local(root / MARKER).lstat()
    except FileNotFoundError:
        require(os.path.samestat(owner, _directory(root)), "プロジェクトフォルダが変更されました。")
        return None
    marker, token = _read_marker(root)
    dirs = tuple((sub, _directory(root / sub)) for sub in FOLDERS)
    area = Area(root, owner, marker, token, dirs)
    area.check()
    return area


def standalone_target(path):
    # Save As to a different file never silently adopts another management marker.
    if not _is_project_file(path):
        return
    marker = storage.local(Path(path).parent / MARKER)
    try:
        marker.lstat()
    except FileNotFoundError:
        return
    raise ValueError("別の管理プロジェクトには上書きできません。別の名前またはフォルダを選んでください。")


def recovery_guard(area, path):
    """Pin an explicitly chosen new standalone destination outside management."""
    path = storage.local(path)
    owner = _directory(path.parent)
    message = "元の管理フォルダの外にある、新規の保存先を選んでください。"

    def check():
        destination = storage.local(path)
        require(destination != area.root and area.root not in destination.parents, message)
        require(os.path.samestat(owner, _directory(destination.parent)), "保存先フォルダが変更されました。")
        for parent in destination.parents:
            info = _directory(parent)
            require(not os.path.samestat(area.owner, info), message)
            try:
                storage.local(parent / MARKER).lstat()
            except FileNotFoundError:
                continue
            raise ValueError("別の管理プロジェクトには保存できません。管理外のフォルダを選んでください。")
        require(os.path.samestat(owner, _directory(destination.parent)), "保存先フォルダが変更されました。")

    check()
    return check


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
    with storage.output(
        project, path, path.suffix, False, guard=lambda: area.guard(path, owner)
    ) as partial:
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
