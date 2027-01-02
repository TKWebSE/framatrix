"""Local paths, strict project schema and transactional writes."""

import contextvars
import errno
import hashlib
import json
import os
import secrets
import stat
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from pathlib import Path, PureWindowsPath
from tempfile import mkdtemp

from .model import Asset, Clip, Credit, Key, Project, Promotion, Speech, Track, require, validate
from .portrait import Motion, Portrait

MEDIA = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".webm",
    ".avi",
    ".wav",
    ".flac",
    ".m4a",
    ".mp3",
    ".ogg",
    ".aac",
}
MAX_BYTES = 16 * 1024 * 1024
# Version 1 is the original schema. Version 2 adds credits, the promotion and image digests.
# Version 3 adds caption styles: font, outline colour, shadow, glow and band colour.
# Version 4 adds the kind of transition (wipe, slide, zoom and so on) beside the dissolve.
# Version 5 adds talking character pictures (立ち絵): variants, lip sync, blinks and motions.
# Version 6 adds caption motion: how a caption enters and leaves, and over how many frames.
NEWEST = 9
CAPTION_STYLE = {
    name: Clip.__dataclass_fields__[name].default
    for name in ("font", "outline_color", "shadow", "shadow_color", "glow", "glow_color", "box_color")
}
TRANSITION_STYLE = {"transition_kind": Clip.__dataclass_fields__["transition_kind"].default}
MOTION_STYLE = {
    name: Clip.__dataclass_fields__[name].default for name in ("text_in", "text_out", "text_frames")
}
OPTIONAL = {**CAPTION_STYLE, **TRANSITION_STYLE, **MOTION_STYLE}


def check_path(value):
    """Check only the form of a path. Never touches the drive or the file system."""
    raw = os.fspath(value)
    require(
        isinstance(raw, str) and not raw.startswith(("//", "\\")) and not any(ord(ch) < 32 for ch in raw),
        "ローカルの絶対パスを指定してください",
    )
    path = Path(raw)
    require(
        path.is_absolute() and ".." not in path.parts and ":" not in raw[len(path.drive) :],
        "無効なファイルパスです",
    )
    if os.name == "nt":
        require(len(path.drive) == 2 and path.drive[0].isascii() and path.drive[0].isalpha())
        for part in path.parts[1:]:
            require(
                not PureWindowsPath(part).is_reserved()
                and not part.endswith((" ", "."))
                and not any(c in part for c in '<>"|?*'),
                "Windows の予約名は使用できません",
            )
    return path


def check_drive(path):
    """Reject network and unknown drives. Detached drives fail here, not in validate()."""
    if os.name == "nt":
        import ctypes

        kind = ctypes.windll.kernel32.GetDriveTypeW(path.anchor)
        require(
            kind not in (0, 1),
            f"ドライブ {path.drive} が見つかりません（外れているか、名前が変わっています）",
        )
        require(kind in (2, 3, 5, 6), "ローカルドライブを指定してください")
    return path


def linked(path):
    """True if the path or any parent is a symbolic link or junction (does not follow them)."""
    return any(part.is_symlink() or part.is_junction() for part in (*reversed(path.parents), path))


def local(value):
    path = check_drive(check_path(value))
    require(not linked(path), "リンクやジャンクションではなく実ファイルを選択してください")
    return path


def image_digest(path, snapshot=None):
    path = local(path)
    limit = 32 * 1024**2
    require(path.is_file() and 0 < path.stat().st_size <= limit, "32 MiB 以下の画像を指定してください。")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(0 < len(data) <= limit, "画像のサイズが不正です。")
    if snapshot is not None:
        with scratch_writer(local(snapshot)) as out:
            out.write(data)
    return hashlib.sha256(data).hexdigest()


def available(path):
    try:
        return local(path).is_file()
    except (OSError, ValueError):
        return False


def _destination(p, path, extension):
    path = local(path)
    require(path.suffix.lower() == extension, f"{extension} ファイルを指定してください")
    for a in p.assets:
        src = check_path(a.path)
        require(path != src and not _same_file(path, src), "素材ファイルは上書きできません")
    return path


def _same_file(path, src):
    if not path.exists():
        return False
    # Only the drive check may classify a source as detached. Do not follow a link
    # or treat an unexpected identity-check error as permission to overwrite.
    try:
        check_drive(src)
    except ValueError:
        return False
    try:
        return path.samefile(local(src))
    except (FileNotFoundError, NotADirectoryError):
        return False


def unchanged(before, now):
    require(
        os.path.samestat(before, now)
        and before.st_mtime_ns == now.st_mtime_ns
        and before.st_size == now.st_size,
        "確認後に保存先が変更されました。別名で保存してください",
    )


# Jobs may nest (e.g. image and video) or run in separate workers.
_active_files = contextvars.ContextVar("scratch_files", default=None)
_leftovers = {}


@contextmanager
def scratch_writer(path):
    """Register only files successfully created by this writer."""
    initial = None
    try:
        with path.open("xb") as stream:
            initial = os.fstat(stream.fileno())
            yield stream
    finally:
        # Windows finalizes modification times on close.
        if initial is not None:
            _record_temporary(path, initial)


def _record_temporary(path, initial=None, external=False):
    files = _active_files.get()
    if files is None:
        return
    try:
        info = path.lstat()
    except OSError:
        return
    if stat.S_ISREG(info.st_mode) and (initial is None or os.path.samestat(initial, info)):
        files[path] = info
        if external:
            files.external.add(path)


class _Created(dict):
    """Files this job created. `external` ones were written by a child process."""

    def __init__(self):
        super().__init__()
        self.external = set()


@contextmanager
def _scratch(parent):
    folder = Path(mkdtemp(dir=parent, prefix=".fmx-"))
    owner = folder.lstat()
    _hide(folder)
    created = _Created()
    token = _active_files.set(created)
    try:
        yield folder
    finally:
        _active_files.reset(token)
        _remove(folder, owner, created)


def _hide(folder):
    # Windows shows dot-folders; keep the scratch folder out of the user's file listing.
    if os.name == "nt":
        import ctypes

        try:  # Only cosmetic: a folder that stays visible is still removed.
            ctypes.windll.kernel32.SetFileAttributesW(str(folder), 0x2)  # FILE_ATTRIBUTE_HIDDEN
        except (AttributeError, OSError):
            pass


def _owned(folder, owner):
    return not linked(folder) and os.path.samestat(owner, folder.lstat())


def _same(before, now):
    return (
        os.path.samestat(before, now)
        and before.st_size == now.st_size
        and before.st_mtime_ns == now.st_mtime_ns
        and before.st_ctime_ns == now.st_ctime_ns
    )


def _clean(folder, owner, files, settling=False):
    """Delete recorded files that are still ours. True when none of ours is left.

    A changed file or directory is no longer ours and is left alone. While the job
    itself is ending (`settling`), a file written by its own FFmpeg may still grow on
    Windows after the killed process was reaped, so that file is matched by identity
    only. Later retries (`sweep`) compare against the state recorded at that point.
    """
    # Never enumerate again on retry.
    if not _owned(folder, owner):
        return True
    external = getattr(files, "external", ())
    for item, before in files.items():
        if item.parent != folder:
            continue
        try:
            now = item.lstat()
        except FileNotFoundError:
            continue
        if settling and item in external and os.path.samestat(before, now):
            files[item] = before = now
        if _same(before, now) and _owned(folder, owner):
            item.unlink()
    if _owned(folder, owner):
        try:
            folder.rmdir()
        except OSError as error:
            if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise
            # Windows can report an empty folder as not empty while a deletion is
            # pending. Retry that; anything actually inside is not ours to remove.
            return not (settling and next(folder.iterdir(), None) is None)
    return True


def sweep(project=None, destination=None):
    """Retry only unchanged, unreferenced files recorded when the job ended."""
    protected = {Path(a.path) for a in project.assets} if project else set()
    if destination is not None:
        protected.add(Path(destination))
    for folder, (owner, files) in list(_leftovers.items()):
        try:
            if not protected.intersection(files):
                _clean(folder, owner, files)
        except FileNotFoundError:
            pass
        except OSError:
            continue
        _leftovers.pop(folder, None)
    return sorted(_leftovers)


def _remove(folder, owner, files):
    # Windows keeps a file locked for a moment after a cancelled FFmpeg exits (or while
    # antivirus scans it). Retry, and never let cleanup hide the original error.
    for delay in (0.05, 0.1, 0.2, 0.4, 0.8, 1.6, 0):
        try:
            if _clean(folder, owner, files, settling=True):
                return
        except FileNotFoundError:
            return
        except PermissionError:
            pass
        except OSError:
            break
        if os.name != "nt" or not delay:
            break
        time.sleep(delay)
    _leftovers[folder] = owner, files  # Retried before the next write and when the app closes.


@dataclass(frozen=True)
class ProjectRevision:
    stat: os.stat_result
    digest: bytes


def _project_snapshot(path):
    path = local(path)
    require(path.suffix.lower() == ".fmx" and path.is_file(), "プロジェクトが見つかりません")
    with path.open("rb") as source:
        info = os.fstat(source.fileno())
        data = source.read(MAX_BYTES + 1)
        unchanged(info, os.fstat(source.fileno()))
    require(len(data) <= MAX_BYTES, "プロジェクトが大きすぎます")
    unchanged(info, local(path).stat())
    return data, ProjectRevision(info, hashlib.sha256(data).digest())


def project_revision(path):
    return _project_snapshot(path)[1]


@contextmanager
def _project_lock(path, before):
    """Serialize the final check and replace between editors, without waiting in Qt."""
    busy = "別のウィンドウで保存中です。別名で保存してください"
    if os.name == "nt":
        # An open destination would prevent Windows from replacing it. The OS
        # deletes this exclusive marker on close, even if the process exits.
        marker = path.with_name(f".fmx-{before.st_dev:x}-{before.st_ino:x}.lock")
        try:
            fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_TEMPORARY | os.O_RDWR, 0o600)
        except (FileExistsError, PermissionError) as error:
            raise ValueError(busy) from error
        try:
            yield
        finally:
            os.close(fd)
    else:
        import fcntl

        with path.open("rb") as current:
            try:
                fcntl.flock(current, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError(busy) from error
            yield


@contextmanager
def output(project, path, extension, overwrite, *, guard=None):
    if guard is not None:
        guard()
    path = _destination(project, path, extension)
    sweep(project, path)
    before = None
    revision = overwrite if isinstance(overwrite, ProjectRevision) else None
    if revision:
        overwrite = revision.stat
    if path.exists():
        if not overwrite:
            raise FileExistsError(f"保存先に同名ファイルがあります: {path.name}")
        require(path.is_file(), "保存先が通常ファイルではありません")
        before = path.stat()
        if overwrite is not True:
            unchanged(overwrite, before)
    elif revision:
        raise ValueError("保存先が移動または削除されました。別名で保存してください")
    with _scratch(path.parent) as folder:
        # FFmpeg opens its own output with -n. Give it a private, unique target.
        name = secrets.token_hex(8) if extension == ".mp4" else "result"
        partial = folder / (name + extension)
        try:
            yield partial
        finally:
            if extension == ".mp4":
                _record_temporary(partial, external=True)
        _destination(project, path, extension)
        if guard is not None:
            guard()
        if before is not None and extension == ".fmx":
            with _project_lock(path, before):
                unchanged(before, local(path).stat())
                if revision:
                    require(
                        project_revision(path).digest == revision.digest,
                        "保存先の内容が変更されました。別名で保存してください",
                    )
                unchanged(before, local(path).stat())
                if guard is not None:
                    guard()
                os.replace(partial, path)
        elif before is not None:
            unchanged(before, path.stat())
            if guard is not None:
                guard()
            os.replace(partial, path)
        elif os.name == "nt":
            os.rename(partial, path)  # Windows fails if destination exists.
        else:
            _create(partial, path)


def _create(partial, path):
    try:
        os.link(partial, path)  # Atomic create-if-absent.
        # Creating the hard link changes ctime on POSIX.
        files = _active_files.get()
        if files and partial in files:
            _record_temporary(partial, files[partial])
        return
    except FileExistsError:
        raise
    except OSError as error:
        if error.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EMLINK, errno.ENOSYS):
            raise
    _rename_new(partial, path)


def _rename_new(partial, path):
    """Never expose a placeholder or replace a file that appeared during the save."""
    import ctypes
    import sys

    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(partial), os.fsencode(path)
    if sys.platform == "linux" and hasattr(libc, "renameat2"):
        # Both paths are absolute. AT_FDCWD = -100, RENAME_NOREPLACE = 1.
        rc = libc.renameat2(-100, src, -100, dst, 1)
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        # RENAME_EXCL
        rc = libc.renamex_np(src, dst, 0x4)
    else:
        rc = None
    if rc == 0:
        return
    code = ctypes.get_errno() if rc is not None else errno.ENOTSUP
    if code in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP):
        raise OSError(code, "安全な新規保存に対応していません。別の保存先を選んでください", path)
    raise OSError(code, os.strerror(code), path)


def _extended(project):
    """True if the project uses anything that the version 1 schema does not have."""
    return (
        project.promotion is not None
        or project.font_credit != Credit()
        or any(a.image_digest or a.credit != Credit() for a in project.assets)
    )


def _styled(project):
    """True if any caption uses a style that the version 2 schema does not have."""
    return any(
        getattr(c, name) != default
        for t in project.tracks
        for c in t.clips
        for name, default in CAPTION_STYLE.items()
    )


def _animated(project):
    """True if any clip is a talking character picture, which the version 4 schema does not have."""
    return any(c.portrait is not None for t in project.tracks for c in t.clips)


def _transitioned(project):
    """True if any clip uses a transition that the version 3 schema does not have."""
    return any(
        getattr(c, name) != default
        for t in project.tracks
        for c in t.clips
        for name, default in TRANSITION_STYLE.items()
    )


def _moving(project):
    """True if any caption sets motion, which the version 5 schema does not have."""
    return any(
        getattr(c, name) != default
        for t in project.tracks
        for c in t.clips
        for name, default in MOTION_STYLE.items()
    )


def project_bytes(project):
    validate(project)
    record = asdict(project)
    # Only the file carries the newer number. In memory every project has version 1.
    if any(t.kind == "se" for t in project.tracks):
        record["version"] = 9
    elif any(a.speech and a.speech.tuning for a in project.assets):
        record["version"] = 8
    elif any(a.speech is not None for a in project.assets):
        record["version"] = 7
    elif _moving(project):
        record["version"] = 6
    elif _animated(project):
        record["version"] = 5
    elif _transitioned(project):
        record["version"] = 4
    elif _styled(project):
        record["version"] = 3
    elif _extended(project):
        record["version"] = 2
    # Default caption styles and transitions are left out, so plain files stay readable by older builds.
    for track in record["tracks"]:
        for clip in track["clips"]:
            for name, default in OPTIONAL.items():
                if clip[name] == default:
                    del clip[name]
            if clip["portrait"] is None:
                del clip["portrait"]
    if project.promotion is None:
        del record["promotion"]
    elif record["promotion"]["advert"] is True:
        # Labelled promotions keep the exact bytes that older builds wrote.
        del record["promotion"]["advert"]
    # Keep files without attribution byte-compatible with the original schema.
    if project.font_credit == Credit():
        del record["font_credit"]
    for obj, asset in zip(record["assets"], project.assets, strict=True):
        if asset.speech is None:
            del obj["speech"]
        elif not asset.speech.tuning:
            del obj["speech"]["tuning"]
        if not asset.image_digest:
            del obj["image_digest"]
        if asset.credit == Credit():
            del obj["credit"]
    data = json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    require(len(data) <= MAX_BYTES, "プロジェクトが大きすぎます")
    return data


def save(project, path, overwrite=False, *, guard=None):
    data = project_bytes(project)
    with output(project, path, ".fmx", overwrite, guard=guard) as partial:
        with scratch_writer(partial) as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    # A rename can change the file ID on FAT. Adopt the published revision
    # only if it still contains the bytes this editor wrote.
    if guard is not None:
        guard()
    published, revision = _project_snapshot(path)
    require(published == data, "保存直後に内容が変更されました。別名で保存してください")
    return revision


def _record(cls, item, **children):
    if type(item) is dict and cls is Asset:
        item.setdefault("image_digest", "")
        if type(item.get("speech")) is dict:
            item["speech"].setdefault("tuning", "")
        item["speech"] = _record(Speech, item["speech"]) if item.get("speech") is not None else None
    if type(item) is dict and cls is Clip:
        for name, default in OPTIONAL.items():
            item.setdefault(name, default)
        pt = item.setdefault("portrait", None)
        if pt is not None:
            item["portrait"] = _record(Portrait, pt, motions=lambda m: _record(Motion, m))
    if type(item) is dict and cls is Project:
        promo = item.get("promotion")
        if type(promo) is dict:
            promo.setdefault("advert", True)
        item["promotion"] = _record(Promotion, promo) if promo is not None else None
    if type(item) is dict and cls in (Project, Asset):
        key = "font_credit" if cls is Project else "credit"
        item[key] = _record(Credit, item[key]) if key in item else Credit()
    require(
        type(item) is dict and item.keys() == {f.name for f in fields(cls)},
        "プロジェクトの項目に過不足があります",
    )
    for name, child in children.items():
        require(type(item[name]) is list)
        item[name] = [child(obj) for obj in item[name]]
    return cls(**item)


def _unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def _read_version(raw):
    """Name a newer format before its unknown fields fail as "missing or extra items"."""
    if type(raw) is dict and type(raw.get("version")) is int:
        require(
            raw["version"] <= NEWEST,
            "新しい版の FRAMATRIX で保存されたファイルです。アプリを更新してください",
        )
        if raw["version"] > 1:
            raw["version"] = 1


def load(path):
    return load_with_revision(path)[0]


def load_with_revision(path):
    """Keep the revision tied to the data actually read, even across a concurrent save."""
    data, revision = _project_snapshot(path)
    try:
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
        _read_version(raw)
        p = _record(
            Project,
            raw,
            assets=lambda a: _record(Asset, a),
            tracks=lambda t: _record(
                Track, t, clips=lambda c: _record(Clip, c, keys=lambda k: _record(Key, k))
            ),
        )
        validate(p)  # Missing or detached sources open as "missing" and can be relinked.
        unchanged(revision.stat, local(path).stat())
        return p, revision
    except (TypeError, RecursionError, UnicodeError, json.JSONDecodeError) as e:
        raise ValueError("プロジェクトのデータが不正です") from e
