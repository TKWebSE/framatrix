"""Desktop shell. Only immutable history snapshots cross the worker boundary."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from . import clip_actions, credits, demo, media, project_folder, render, storage
from .asset_list import FORMAT, AssetList
from .controls import Inspector, Screen, button, combo, label, row, spin
from .export_path import mp4_destination, suggest_mp4
from .manga_dialog import MangaDialog
from .model import KINDS, TITLES, Clip, History, Project, Track, require, resize, retime, split, trim
from .modes import ModeDialog, mode_name, over_short_limit
from .portrait import drop_asset
from .portrait_panel import PortraitPanel
from .preview import ProxyCache, source_identity
from .project_save_path import project_name, suggest_fmx
from .scene_dialog import SceneDialog
from .srt_dialog import SrtDialog
from .story_dialog import StoryDialog
from .style import STYLE
from .timeline import Timeline, asset_clip, timecode
from .voice_art import microphone
from .voice_dialog import VoiceDialog
from .voice_start import Service
from .voicevox import Engine, VoiceError

FILTER = "メディア (" + " ".join("*" + x for x in sorted(storage.MEDIA)) + ")"
PROJECT = "FRAMATRIX (*.fmx)"
MANAGEMENT_UNSET = object()
SIZES = [
    (1920, 1080),
    (1280, 720),
    (1080, 1920),
    (720, 1280),
    (1080, 1080),
    (720, 720),
    (3840, 2160),
    (2160, 3840),
    (640, 360),
]


def panel(*items):
    w = QWidget()
    w.setObjectName("panel")
    layout = QVBoxLayout(w)
    layout.setContentsMargins(12, 8, 12, 8)
    layout.setSpacing(8)
    for item in items:
        layout.addWidget(item)
    return w


def scrolling(content):
    """Let a tall side panel scroll instead of forcing a minimum window height."""
    scroll = QScrollArea()
    scroll.setObjectName("panelScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(content)
    # Keep every control at full width even while the vertical scroll bar is shown.
    bar = scroll.verticalScrollBar().sizeHint().width()
    scroll.setMinimumWidth(content.minimumSizeHint().width() + bar)
    scroll.setMinimumHeight(140)
    return scroll


class Worker(QThread):
    percent = Signal(int)

    def __init__(self, kind, action):
        super().__init__()
        self.kind, self.action = kind, action
        self.stop = Event()
        self.result = self.error = None

    def run(self):
        try:
            self.result = self.action(self.stop, self.percent.emit)
        except Exception as error:
            self.error = error


TYPING = (QLineEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)

# Jobs that run while the user keeps editing or watching: a paused frame, and the next
# section of the preview rendered during playback. Any other job blocks the editor.
BACKGROUND = ("静止画", "先読み")
# Uncached 10-second blocks rendered per preview section: one before the first picture,
# then more in each read-ahead while the previous section plays.
FIRST_BLOCKS, MOST_BLOCKS = 1, 6


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.copied_clips = None
        self.history = History(Project.fresh())
        self.saved, self.path = self.project, None
        self.managed_area = None
        self.file_revision = None
        self.lane, self.index = -1, -1
        self.frame = 0
        self.manga_dialog = None
        self.story_profiles = ()  # Session-only until explicitly saved as JSON.
        self.voice_service = Service()
        self.voice_dialog = None
        self.srt_dialog = None
        self.whisper_model = None  # Model file chosen for automatic subtitles in this session.
        self.scene_dialog = None
        self.job = self.pending = None
        self.closing = False
        self.confirming_close = False
        self.close_after_dialog = False
        self.found = {}  # Source path -> usable, so edits do not re-check every file.
        self.cache = TemporaryDirectory(prefix="framatrix-", ignore_cleanup_errors=True)
        self.proxy = None
        self.still_renderer = render.StillRenderer()
        self.still_idle = QTimer(self)
        self.still_idle.setSingleShot(True)
        self.still_idle.timeout.connect(self.still_renderer.close)
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.sink)
        self.autoplay = False
        self.proxy_identity = None
        self.proxy_range = None  # (first frame, end frame) of the timeline in self.proxy
        self.ahead = None  # The next section, rendered while this one plays.
        self.waiting = False  # Playback reached the end of a section before the next was ready.
        self.blocks = FIRST_BLOCKS
        self.preview_cache = ProxyCache(self.cache.name)
        self.player.mediaStatusChanged.connect(self.media_status)
        self.player.playbackStateChanged.connect(self.play_state)
        self.player.errorOccurred.connect(self.play_error)
        self.sink.videoFrameChanged.connect(self.video_frame, Qt.ConnectionType.QueuedConnection)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.still)
        self.setStyleSheet(STYLE)
        self.resize(1380, 900)
        self.build()
        # Text editors and their viewports can otherwise accept Explorer's MoveAction.
        # Only the main window may negotiate a file drop.
        for child in self.findChildren(QWidget):
            child.setAcceptDrops(False)
        self.setAcceptDrops(True)
        self.refresh()

    @property
    def project(self):
        return self.history.project

    @property
    def current(self):
        if 0 <= self.lane < len(self.project.tracks):
            clips = self.project.tracks[self.lane].clips
            if 0 <= self.index < len(clips):
                return clips[self.index]
        return None

    def build(self):
        self.setCentralWidget(QWidget())
        shell = QVBoxLayout(self.centralWidget())
        shell.setContentsMargins(8, 8, 8, 8)
        shell.setSpacing(8)
        self.quality = combo(["高画質", "標準画質", "軽量", "ビットレート指定"], "quality")
        self.bitrate = spin("bitrate", 100, 100000, 500)
        self.bitrate.setValue(8000)
        self.bitrate.setSuffix(" kbps")
        self.bitrate.hide()
        self.quality.currentIndexChanged.connect(lambda i: self.bitrate.setVisible(i == 3))
        self.header = row(
            label(" ▦  FRAMATRIX  ", "logo"),
            button("新規", "newProject", self.new),
            button("開く", "openProject", self.open),
            button("保存", "save", self.save),
            button("別名で保存", "saveAs", lambda: self.save(True)),
            button("自動生成モード", "autoGenerate", self.auto_generate),
            None,
            self.quality,
            self.bitrate,
            button("  MP4 書き出し  ", "exportVideo", self.export),
        )
        shell.addWidget(self.header)
        self.main = QSplitter(Qt.Orientation.Vertical)
        self.main.setChildrenCollapsible(False)
        self.main.setHandleWidth(8)
        self.top = QSplitter()
        self.top.setChildrenCollapsible(False)
        self.top.setHandleWidth(8)
        self.top.addWidget(scrolling(self.library()))
        self.top.addWidget(self.monitor())
        self.inspector = Inspector()
        self.inspector.apply.connect(self.apply_clip)
        self.inspector.seek.connect(self.seek)
        self.portraits = PortraitPanel()
        self.portraits.apply.connect(self.apply_portrait)
        self.inspector.tabs.addTab(self.portraits, "立ち絵")
        # The portrait page has its own apply button; the shared one would apply other pages.
        self.inspector.tabs.currentChanged.connect(
            lambda i: self.inspector.commit.setVisible(self.inspector.tabs.widget(i) is not self.portraits)
        )
        self.top.addWidget(panel(self.inspector))
        self.top.setSizes([270, 760, 300])
        # When the window narrows, the preview gives up width first and the side
        # panels keep theirs until the preview reaches its minimum.
        for index, stretch in enumerate((0, 1, 0)):
            self.top.setStretchFactor(index, stretch)
        self.main.addWidget(self.top)
        self.main.addWidget(self.editor())
        self.main.setSizes([460, 330])
        shell.addWidget(self.main)
        self.status = label(
            "素材をドロップするか「取り込み」で選び、タイムラインに配置してください。", "hint"
        )
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.peak = label("ピーク   —", "hint")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(125)
        self.stop = button("中止", "cancelJob", self.cancel)
        self.stop.hide()
        self.progress.hide()
        self.export_notes = None
        self.show_notes = button("概要欄のクレジット", "exportCredits", self.show_export_credits)
        self.show_notes.hide()
        shell.addWidget(row(self.status, self.show_notes, self.peak, self.progress, self.stop))
        for hotkey, action in (
            ("Ctrl+S", self.save),
            ("Ctrl+O", self.open),
            ("Ctrl+N", self.new),
            ("Ctrl+Z", self.undo),
            ("Ctrl+Y", self.redo),
            ("Ctrl+B", self.cut),
        ):
            QShortcut(QKeySequence(hotkey), self, activated=lambda fn=action: self.shortcut(fn))
        for hotkey, action, yield_to in (
            ("Space", "play", ()),
            ("Delete", "delete_clip", (QListWidget,)),  # In the media list it would read as
            ("Backspace", "delete_clip", (QListWidget,)),  # "remove this file".
        ):
            QShortcut(
                QKeySequence(hotkey),
                self,
                activated=lambda name=action, also=yield_to: self.single_key(name, also),
            )

    def shortcut(self, fn):
        if self.main.isEnabled():
            fn()

    def keyPressEvent(self, event):
        # Arrow keys arrive here only when the focused widget did not use them, so sliders
        # and number boxes keep them.
        steps = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}
        if (
            event.key() in steps
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and self.main.isEnabled()
            and not isinstance(QApplication.focusWidget(), TYPING)
        ):
            self.seek(self.frame + steps[event.key()])
            event.accept()
            return
        super().keyPressEvent(event)

    def single_key(self, name, yield_to):
        # Text and number fields claim Space and Delete before a shortcut sees them. Buttons,
        # check boxes and lists do not, so Space plays even right after clicking a button.
        if self.main.isEnabled() and not isinstance(QApplication.focusWidget(), TYPING + yield_to):
            getattr(self, name)()

    def library(self):
        self.asset_style = None
        self.assets = AssetList(self)
        self.assets.setObjectName("assets")
        self.assets.setToolTip(
            "外部ファイルをここにドロップして取り込み。素材を1件つかんでトラックへ配置。"
        )
        self.assets.itemDoubleClicked.connect(lambda _: self.add())
        self.assets.setMinimumSize(185, 75)
        # Fill the spare height but do not ask for more, so the media panel scrolls
        # only when its buttons really do not fit.
        self.assets.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.sizes = combo([f"{w} × {h}" for w, h in SIZES], "resolution")
        self.fps = combo(["24", "25", "30", "50", "60"], "fps")
        self.background = QLineEdit()
        self.background.setObjectName("background")
        self.background.setMaximumWidth(106)
        self.background.setToolTip("背景色 (#RRGGBB)")
        self.sizes.activated.connect(lambda _: self.settings())
        self.fps.activated.connect(lambda _: self.settings())
        self.background.editingFinished.connect(self.settings)
        self.voice_button = button(
            "VOICEVOX ナレーション", "voicevox", self.narrate, "VOICEVOX ナレーションを追加"
        )
        self.voice_button.setIconSize(QSize(21, 21))
        self.voice_symbol = microphone()
        self.voice_button.setIcon(self.voice_symbol)
        self.approved_art = None
        content = panel(
            row(
                label("素材", "panelTitle"),
                None,
                button(
                    "クレジット",
                    "editCredits",
                    self.edit_credits,
                    "使用素材の一覧・概要欄のコピー・素材とフォントの表記",
                ),
                button("＋ 取り込み", "importMedia", self.import_files),
                wrap=True,
            ),
            self.assets,
            row(
                button("再リンク", "relink", self.relink),
                button("一覧から外す", "removeMedia", self.remove_asset),
                wrap=True,
            ),
            button("＋ タイムラインに配置", "addClip", self.add),
            self.voice_button,
            button(
                "＋ AI 映像素材",
                "scene",
                self.make_scene,
                "この PC の ComfyUI で画像と短い無音動画を生成します",
            ),
            label("プロジェクト", "panelTitle"),
            row(self.sizes, self.fps, label("fps", "hint"), wrap=True),
            row(label("背景色", "hint"), None, self.background),
        )
        # The list takes all spare height; the buttons keep their natural size.
        content.layout().setStretchFactor(self.assets, 1)
        return content

    def monitor(self):
        self.screen = Screen()
        self.mode = label("", "videoMode")
        self.mode.setStyleSheet("color: #64deca; font-weight: bold;")
        self.short_notice = label("3分を超えています。長さを変えずに書き出せます。", "shortNotice")
        self.short_notice.setStyleSheet("color: #ffc779;")
        self.preview_size = combo(["低負荷  360p", "標準  540p", "高精細  720p"], "previewSize")
        self.preview_size.activated.connect(lambda _: self.refresh())
        self.clock = label("", "clock")
        self.duration = label("", "hint")
        self.play_btn = button(" ▶ 再生 ", "play", self.play, "初回は合成プレビューを準備します")
        return panel(
            row(label("プレビュー", "panelTitle"), self.mode, None, self.preview_size, wrap=True),
            self.short_notice,
            self.screen,
            row(
                self.clock,
                self.duration,
                None,
                button("｜◀", "home", lambda: self.seek(0), "先頭"),
                button("−1", "previous", lambda: self.seek(self.frame - 1), "1フレーム戻る"),
                self.play_btn,
                button("+1", "next", lambda: self.seek(self.frame + 1), "1フレーム進む"),
                button("▶｜", "end", lambda: self.seek(self.project.duration - 1), "終端"),
            ),
        )

    def editor(self):
        self.timeline = Timeline()
        self.timeline.selected.connect(self.select)
        self.timeline.edit_speech.connect(self.edit_speech)
        self.timeline.extend_selection.connect(self.extend_selection)
        self.clip_menu = QMenu(self)
        self.clip_menu.setObjectName("clipMenu")
        self.clip_button = button(
            "クリップ ▾",
            "clipActions",
            self.show_clip_menu,
            "Ctrl＋クリックで複数選択。コピー・貼り付け・複製・詰めて削除",
        )
        for title, key, method in (
            ("コピー", "Ctrl+C", "copy_clips"),
            ("貼り付け", "Ctrl+V", "paste_clips"),
            ("複製", "Ctrl+D", "duplicate_clips"),
            ("詰めて削除（全トラック）", "Shift+Delete", "ripple_delete"),
        ):
            action = self.clip_menu.addAction(f"{title}\t{key}")
            action.setObjectName(method)
            action.triggered.connect(getattr(self, method))
            QShortcut(
                QKeySequence(key), self, activated=lambda name=method: self.single_key(name, (QListWidget,))
            )
        self.timeline.toggle.connect(self.toggle_track)
        self.timeline.seek.connect(self.seek)
        self.timeline.edited.connect(self.drag)
        self.undo_btn = button("↶ 戻す", "undo", self.undo)
        self.redo_btn = button("↷ やり直す", "redo", self.redo)
        self.position = spin("frame", 0, 5184000)
        self.position.setMinimumWidth(87)
        self.position.setSuffix(" f")
        self.position.valueChanged.connect(self.seek)
        self.snap = QCheckBox("スナップ")
        self.snap.setChecked(True)
        self.snap.toggled.connect(lambda on: setattr(self.timeline, "snapping", on))
        self.waves = QCheckBox("波形・縮小画像")
        self.waves.setObjectName("overview")
        self.waves.setToolTip("クリップに音の波形と映像の縮小画像を表示")
        self.waves.setChecked(True)
        self.waves.toggled.connect(self.show_overview)
        zoom = QSlider(Qt.Orientation.Horizontal)
        zoom.setObjectName("zoom")
        zoom.setRange(-6, 6)
        zoom.setValue(0)
        zoom.setFixedWidth(90)
        zoom.valueChanged.connect(self.zoom)
        self.kind = combo(list(TITLES.values()), "trackKind")
        self.kind.setCurrentIndex(2)
        self.kind.setMaximumWidth(112)
        return panel(
            row(
                self.undo_btn,
                self.redo_btn,
                button("＋ 字幕", "addText", lambda: self.add(True)),
                button("SRT", "srt", self.subtitles, "SRT 字幕の取り込み・書き出し・自動文字起こし"),
                button("分割", "splitClip", self.cut),
                button("削除", "deleteClip", self.delete_clip),
                self.clip_button,
                self.position,
                self.snap,
                self.waves,
                None,
                self.kind,
                button("＋ 追加", "addTrack", self.add_track, "トラックを追加"),
                button("↑", "trackUp", lambda: self.shift(-1), "選択したトラックを上へ"),
                button("↓", "trackDown", lambda: self.shift(1), "選択したトラックを下へ"),
                button("− 削除", "removeTrack", self.drop_track, "選択したトラックを削除"),
                label("  −", "hint"),
                zoom,
                label("＋", "hint"),
            ),
            self.timeline,
        )

    def show_overview(self, on):
        self.timeline.show_overview = on
        self.timeline.viewport().update()

    def zoom(self, power):
        self.timeline.zoom = 3 * 2 ** (power * 0.75)
        self.timeline.bounds()
        self.timeline.follow(self.frame)

    def message(self, text):
        self.status.setText(text)
        self.status.setToolTip(text.replace("<", "＜"))

    def warn(self, error):
        text = str(error).replace("<", "＜")
        self.message(text)
        QMessageBox.warning(self, "FRAMATRIX", text)

    def ask(self, text):
        return (
            QMessageBox.question(
                self,
                "FRAMATRIX",
                text.replace("<", "＜"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def ask_unsaved(self):
        prompt = QMessageBox(self)
        prompt.setWindowTitle("FRAMATRIX")
        prompt.setIcon(QMessageBox.Icon.Question)
        prompt.setText("未保存の変更があります。")
        action = "閉じる" if self.confirming_close else "続ける"
        prompt.setInformativeText(f"編集中の内容を保存して{action}か、破棄するか選択してください。")
        save = prompt.addButton("保存して" + action, QMessageBox.ButtonRole.AcceptRole)
        discard = prompt.addButton("破棄して" + action, QMessageBox.ButtonRole.DestructiveRole)
        cancel = prompt.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        selected = prompt.clickedButton()
        if selected is save:
            return "save"
        if selected is discard:
            return "discard"
        return "cancel"

    def discard(self):
        if self.project == self.saved:
            return True
        snapshot = self.project
        context = (self.path, self.file_revision, self.managed_area)
        choice = self.ask_unsaved()
        if self.project is not snapshot or context != (self.path, self.file_revision, self.managed_area):
            self.message("確認中に編集内容が変更されました。もう一度操作してください。")
            return False
        if choice == "discard":
            return True
        if choice == "save":
            return self.save(expected=snapshot)
        return False

    def update_title(self):
        name = self.path.name if self.path else "新規プロジェクト"
        self.setWindowTitle(("● " if self.project != self.saved else "") + name + "   —   FRAMATRIX")

    def managed(self):
        """Validate the identity pinned when this edit was opened or created."""
        if self.managed_area is not None:
            self.managed_area.check()
        return self.managed_area

    def replace(self, p, path=None, revision=None, *, managed_area=MANAGEMENT_UNSET):
        area = project_folder.for_project(path) if managed_area is MANAGEMENT_UNSET else managed_area
        if path is not None and revision is None:
            saved, revision = storage.load_with_revision(path)
            require(saved == p, "生成後にプロジェクトが変更されました。開き直してください。")
        if area is not None:
            area.check()
        self.preview_cache.clear()
        # A paused frame may still be drawing: forget the pictures, keep its decoders to it.
        self.still_renderer.frames.clear()
        self.history = History(p)
        self.copied_clips = None
        self.path, self.saved = path, p
        self.managed_area = area
        self.file_revision = revision
        self.found.clear()
        self.lane, self.index = -1, -1
        self.frame = 0
        self.refresh()
        self.message("プロジェクトを開きました" if path else "新しいプロジェクトを作成しました")

    def sample(self):
        if not self.discard():
            return
        folder = QFileDialog.getExistingDirectory(self, "30秒の無音サンプルを作る場所を選択")
        if folder:
            try:
                path = demo.create(folder)
                project, revision = storage.load_with_revision(path)
                self.replace(project, path, revision)
                self.seek(106)
                self.select(0, 0)
                self.message(f"サンプルを作成しました   {path}")
            except (OSError, ValueError) as e:
                self.warn(e)

    def new(self):
        if not self.discard():
            return
        dialog = ModeDialog(self)
        if dialog.exec():
            try:
                path, revision, area = project_folder.create(
                    dialog.parent_folder.text(), dialog.name.text(), dialog.project, with_area=True
                )
                self.replace(dialog.project, path, revision, managed_area=area)
                self.message(f"新しいプロジェクトフォルダを作成しました   {path.parent}")
            except (ValueError, OSError) as error:
                self.warn(error)
        dialog.deleteLater()

    def project_dialog_start(self, *, writing, recovery=False):
        path = None if recovery else self.path
        if path is not None:
            try:
                self.managed()
            except ValueError:
                path = None  # Do not center a dialog on replaced management.
        return str(project_folder.dialog_start(path, writing=writing))

    def open(self):
        if not self.discard():
            return
        try:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "プロジェクトを開く",
                self.project_dialog_start(writing=False),
                PROJECT,
                options=QFileDialog.Option.DontResolveSymlinks,
            )
            if path:
                area = project_folder.for_project(Path(path))
                project, revision = storage.load_with_revision(path)
                self.replace(project, Path(path), revision, managed_area=area)
        except (ValueError, OSError) as e:
            self.warn(e)

    def destination(self, title, pattern, ext, *, exclusive=False):
        initial = ""
        options = QFileDialog.Option.DontConfirmOverwrite
        if ext == ".mp4":
            area = self.managed()
            initial = suggest_mp4(area.directory("exports") if area else None)
            options |= QFileDialog.Option.DontResolveSymlinks
        elif ext == ".fmx":
            folder = self.project_dialog_start(writing=True, recovery=exclusive)
            initial = suggest_fmx(folder, project_name(self.project, self.path))
            options |= QFileDialog.Option.DontResolveSymlinks
        name, _ = QFileDialog.getSaveFileName(self, title, initial, pattern, options=options)
        if not name:
            return None
        if ext == ".mp4":
            path = mp4_destination(name)
        else:
            path = storage.local(name if Path(name).suffix else name + ext)
        require(path.suffix.lower() == ext, ext + " を指定してください")
        exists = False
        if path.exists():
            require(
                not exclusive, "救出保存では既存ファイルを上書きできません。新しい名前を指定してください。"
            )
            exists = storage.project_revision(path) if ext == ".fmx" else path.stat()
        if exists and not self.ask(f"既存ファイルを置き換えますか？\n{path}"):
            return None
        return path, exists

    def save(self, as_new=False, *, expected=None):
        context = (self.path, self.file_revision, self.managed_area)
        try:
            area = self.managed_area
            recovery = False
            if area is not None:
                try:
                    area.check()
                except ValueError:
                    if not as_new:
                        raise
                    recovery = True
            result = (
                (self.path, self.file_revision)
                if self.path and not as_new
                else (
                    self.destination(
                        "管理元への保存不可：新規ファイルへ救出保存", PROJECT, ".fmx", exclusive=True
                    )
                    if recovery
                    else self.destination("プロジェクトを保存", PROJECT, ".fmx")
                )
            )
            if result:
                if expected is not None:
                    require(
                        self.project is expected
                        and context == (self.path, self.file_revision, self.managed_area),
                        "保存先の選択中に編集内容が変更されました。もう一度保存してください。",
                    )
                path, overwrite = result
                same = self.path is not None and Path(path) == Path(self.path)

                if recovery:
                    require(not same and not overwrite, "救出保存では別の新規ファイルを指定してください。")
                    guard = project_folder.recovery_guard(area, path)
                else:

                    def guard():
                        if area is not None:
                            area.check()
                        if not same:
                            project_folder.standalone_target(path)

                # Save As is an explicit standalone edit, not a migration or an
                # invitation to adopt a marker from a different project.
                guard()
                revision = storage.save(self.project, path, overwrite=overwrite, guard=guard)
                self.path, self.saved = path, self.project
                self.managed_area = area if same else None
                self.file_revision = revision
                self.update_title()
                if recovery:
                    self.message(
                        "別の場所に編集内容を救出保存しました。移動した素材は再リンクしてください。"
                    )
                else:
                    self.message(f"保存しました   {path}")
                return True
        except (ValueError, OSError) as e:
            self.warn(e)
        return False

    def auto_generate(self):
        self.autoplay = False
        self.waiting = False
        self.player.pause()
        dialog = self.manga_dialog = MangaDialog(self, Worker)
        dialog.finished.connect(self.manga_finished)
        dialog.open()

    def story_generate(self):
        dialog = self.manga_dialog = StoryDialog(self, Worker)
        dialog.finished.connect(self.manga_finished)
        dialog.open()

    def manga_finished(self, accepted):
        dialog, self.manga_dialog = self.manga_dialog, None
        dialog.deleteLater()
        if not accepted and not self.close_after_dialog:
            if dialog.template_switch == "story":
                self.story_generate()
                return
            if dialog.template_switch == "manga":
                self.auto_generate()
                return
        if accepted:
            project, path = dialog.result_project
            if self.close_after_dialog or not self.discard():
                self.message(f"編集中の内容を保持しました。生成済みの作品はこちらです    {path}")
                return
            try:
                self.replace(project, path)
                if isinstance(dialog, MangaDialog):
                    # Always open at the start (frame 0) with the first caption ready to edit.
                    self.select_manga_caption(0)
                self.message(f"生成しました。説明欄.txt とプロジェクトの保存先    {path.parent}")
            except (ValueError, OSError) as error:
                self.warn(error)

    def select_manga_caption(self, scene):
        # Each scene has one shot, but its script may span several caption clips.
        shots = next((t.clips for t in self.project.tracks if t.kind == "video"), [])
        if not 0 <= scene < len(shots):
            return
        start = shots[scene].start
        for lane, track in enumerate(self.project.tracks):
            if track.kind != "subtitle" or track.name != "字幕":
                continue
            for index, clip in enumerate(track.clips):
                if clip.start == start:
                    self.seek(start)
                    self.select(lane, index)
                    self.timeline.verticalScrollBar().setValue(0)
                    self.inspector.controls["text"].setFocus()
                    return

    def edit_credits(self):
        dialog = credits.EditCredits(self, self.assets.currentRow())
        dialog.exec()
        dialog.deleteLater()

    def show_export_credits(self):
        if self.export_notes is not None:
            dialog = credits.ExportCredits(self, self.export_notes)
            dialog.exec()
            dialog.deleteLater()

    def clear_export_credits(self):
        self.export_notes = None
        self.show_notes.hide()

    def prepare_voice(self):
        service = self.voice_service
        if not service.approved or service.job:
            return
        self.message("VOICEVOX を準備中…")
        service.engine = Engine()
        service.job = Worker("VOICEVOX を準備", lambda stop, report: service.prepare(service.engine))
        service.job.finished.connect(self.voice_prepared)
        service.job.start()

    def voice_prepared(self):
        service = self.voice_service
        job, service.job = service.job, None
        job.wait()
        job.deleteLater()
        if self.closing:
            if not self.job:
                self.close()
            return
        service.error = (
            str(job.error)
            if isinstance(job.error, VoiceError)
            else ("起動できませんでした。" if job.error else "")
        )
        if not self.job:
            self.message(service.error or "VOICEVOX の準備ができました")
        if self.voice_dialog and self.voice_dialog.isVisible():
            self.voice_dialog.ready()

    def edit_speech(self, lane, index):
        if self.job or self.voice_dialog:
            return
        asset = self.project.assets[self.project.tracks[lane].clips[index].asset]
        if asset.speech is None:
            return self.message("この音声には台本情報がありません。新規ナレーションから作成してください。")
        self.select(lane, index)
        self.narrate(target=(lane, index))

    def narrate(self, *, target=None):
        self.autoplay = False
        self.waiting = False
        self.player.pause()
        dialog = self.voice_dialog = VoiceDialog(self, Worker, target)
        dialog.finished.connect(self.voice_finished)
        dialog.open()

    def voice_finished(self):
        self.voice_dialog.deleteLater()
        self.voice_dialog = None

    def make_scene(self):
        self.autoplay = False
        self.waiting = False
        self.player.pause()
        dialog = self.scene_dialog = SceneDialog(self, Worker)
        dialog.finished.connect(self.scene_finished)
        dialog.open()

    def scene_finished(self):
        self.scene_dialog.deleteLater()
        self.scene_dialog = None

    def import_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "素材を取り込む", "", FILTER)
        if paths:
            self.import_paths(paths)

    def import_paths(self, paths):
        try:
            area = self.managed()
        except (ValueError, OSError) as error:
            self.warn(error)
            return
        copy = area is not None and self.ask(
            "素材をプロジェクトの assets フォルダにコピーしますか？\n"
            "はい：コピーして使用（元ファイルはそのまま）\n"
            "いいえ：従来通り元の場所を参照"
        )
        project = self.project

        def inspect(stop, report):
            if area is not None:
                area.check()
            assets = []
            for i, path in enumerate(paths):
                if stop.is_set():
                    raise render.Cancelled()
                assets.append(media.probe(path))
                report((i + 1) * 100 // len(paths))
            if copy:
                for i, asset in enumerate(assets):
                    if stop.is_set():
                        raise render.Cancelled()
                    assets[i] = project_folder.copy_asset(area, project, asset, stop)
            if area is not None:
                area.check()
            return assets

        self.launch("取り込み", inspect)

    def _drop_paths(self, event, dropped=False):
        event.ignore()
        if self.closing or not self.main.isEnabled() or QApplication.activeModalWidget() is not None:
            return
        if not event.possibleActions() & Qt.DropAction.CopyAction or not event.mimeData().hasUrls():
            return
        urls = event.mimeData().urls()
        if not urls:
            return
        # Check syntax only here. The import worker validates drives, links and files.
        paths = []
        try:
            require(len(self.project.assets) + len(urls) <= 5000, "素材は合計5000件までです")
            for url in urls:
                require(
                    url.isValid()
                    and url.isLocalFile()
                    and not url.authority()
                    and not url.hasQuery()
                    and not url.hasFragment(),
                    "PC 内の素材ファイルをドロップしてください",
                )
                path = storage.check_path(url.toLocalFile())
                require(path.suffix.lower() in storage.MEDIA, f"非対応の素材形式です: {path.name}")
                paths.append(str(path))
        except ValueError as error:
            # Qt repeats a refused drag on every mouse move and never sends its drop, so this is
            # the only place to give the reason. Say it once instead of on every move.
            if dropped or self.status.text() != str(error):
                self.message(str(error))
            return

        # Explorer may propose Move. Never authorize removal of the source files.
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        return paths

    def asset_drag(self, event, *, enter=False, drop=False):
        if not self.assets.active and not event.mimeData().hasFormat(FORMAT):
            return False
        event.ignore()
        t = self.timeline
        index = self.assets.index_for(event)
        if (
            index is None
            or self.closing
            or not self.main.isEnabled()
            or QApplication.activeModalWidget() is not None
        ):
            t.set_placement(None)
            return True
        target = t.place_at(index, t.viewport().mapFrom(self, event.position().toPoint()))
        t.set_placement(None if drop else target)
        # Accept entry over the source list so Qt keeps sending drag moves.
        if not target and not enter:
            self.message(
                "画像・動画は映像かオーバーレイへ、音声はナレーション・BGM・SEへ配置してください。"
            )
            return True
        if target:
            lane, c = target
            if drop:
                if not self.insert_clip(lane, c, head=c.start):
                    return True
            else:
                self.message(
                    f"{self.project.tracks[lane].name} に配置　{timecode(c.start, self.project.fps)}"
                )
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        return True

    def highlight_assets(self, active):
        if active and self.asset_style is None:
            self.asset_style = self.assets.styleSheet()
            self.assets.setStyleSheet(self.asset_style + " border:2px solid #49D7C2;")
        if not active and self.asset_style is not None:
            self.assets.setStyleSheet(self.asset_style)
            self.asset_style = None

    def dragLeaveEvent(self, event):
        self.highlight_assets(False)
        self.timeline.set_placement(None)
        super().dragLeaveEvent(event)

    def dragEnterEvent(self, event):
        if not self.asset_drag(event, enter=True):
            self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if not self.asset_drag(event):
            allowed = bool(self._drop_paths(event))
            self.highlight_assets(allowed)
            if allowed:
                event.accept(self.rect())

    def dropEvent(self, event):
        self.highlight_assets(False)
        if self.asset_drag(event, drop=True):
            return
        paths = self._drop_paths(event, dropped=True)
        if paths:
            self.import_paths(paths)

    def relink(self):
        i = self.assets.currentRow()
        if i < 0:
            return self.message("一覧から素材を選択してください")
        path, _ = QFileDialog.getOpenFileName(self, "素材を再リンク", "", FILTER)
        if path:
            original = self.project.assets[i]

            def inspect(stop, report):
                asset = media.probe(path)
                if original.image_digest:
                    require(
                        storage.image_digest(path) == original.image_digest,
                        "確認した画像と内容が違います。別の画像を使う場合は再生成してください。",
                    )
                    asset.image_digest = original.image_digest
                return i, asset

            self.launch("再リンク", inspect)

    def remove_asset(self):
        idx = self.assets.currentRow()
        if idx < 0:
            return self.message("一覧から素材を選択してください")
        if not self.ask("素材の参照と使用中のクリップを外しますか？ 元のファイルは残ります。"):
            return

        def remove(p):
            p.assets.pop(idx)
            drop_asset(p, idx)
            for track in p.tracks:
                track.clips = [c for c in track.clips if c.asset != idx]
                for c in track.clips:
                    if c.asset is not None and c.asset > idx:
                        c.asset -= 1

        self.edit(remove, (-1, -1))

    def edit(self, fn, selection=None, head=None):
        try:
            self.history.apply(fn)
        except (ValueError, OSError) as e:
            self.warn(e)
            return False
        if selection is not None:
            self.lane, self.index = selection
        if head is not None:
            self.frame = head
        self.refresh(selection is not None)
        return True

    def settings(self):
        if not self.main.isEnabled():
            return
        width, height = map(int, self.sizes.currentText().split(" × "))
        fps = int(self.fps.currentText())
        bg = self.background.text()
        old = self.project
        if (width, height, fps, bg) == (old.width, old.height, old.fps, old.background):
            return

        def apply(p):
            if p.fps != fps:
                retime(p, fps)
            resize(p, width, height)
            p.background = bg

        if not self.edit(apply, head=round(self.frame * fps / old.fps)):
            self.refresh()

    def refresh(self, switch=False):
        self.clear_export_credits()
        self.invalidate()
        self.update_title()
        self.undo_btn.setEnabled(bool(self.history.past))
        self.redo_btn.setEnabled(bool(self.history.future))
        p = self.project
        for w, value in ((self.sizes, f"{p.width} × {p.height}"), (self.fps, str(p.fps))):
            if w.findText(value) < 0:
                w.addItem(value)
            w.setCurrentText(value)
        self.mode.setText(mode_name(p))
        self.short_notice.setVisible(over_short_limit(p))
        self.background.setText(p.background)
        self.list_assets()
        self.frame = min(max(0, p.duration - 1), self.frame)
        self.select(self.lane, self.index, switch)
        self.show_position(self.frame)
        self.peak.setText("ピーク   —")
        if not p.duration:
            self.screen.display(QImage())
        if p.duration:
            self.timer.start(75)

    def list_assets(self, recheck=False):
        """Check files only for new or relinked sources, or on request (window activation)."""
        p = self.project
        if recheck:
            self.found.clear()
        for a in p.assets:
            if a.path not in self.found:
                self.found[a.path] = storage.available(a.path)
        rows = []
        for a in p.assets:
            kind = {"video": "映像", "image": "画像", "audio": "音声"}[a.kind]
            missing = "" if self.found[a.path] else "⚠ 欠損  "
            duration = f"   {a.duration:.2f} 秒" if a.duration else ""
            dims = f"   {a.width}×{a.height}" if a.width else ""
            rows.append(f"{missing}{Path(a.path).name}\n{kind}{duration}{dims}")
        if rows == [self.assets.item(i).text() for i in range(self.assets.count())]:
            return
        selected = self.assets.currentRow()
        self.assets.clear()
        self.assets.addItems(rows)
        if p.assets:
            self.assets.setCurrentRow(max(0, min(len(p.assets) - 1, selected)))

    def changeEvent(self, event):
        super().changeEvent(event)
        # Drives can be plugged in or files moved while the window is in the background.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self.project.assets:
            self.list_assets(recheck=True)
            self.timeline.overview.forget()
            self.timeline.viewport().update()

    def select(self, lane, index, switch=True):
        self.lane, self.index = lane, index
        self.timeline.sync(self.project, lane, index)
        self.inspector.show_clip(self.current, self.frame, switch=switch)
        track = self.project.tracks[lane] if self.current else None
        self.portraits.show_clip(self.project, track, self.current)
        if self.current:
            self.message(
                f"選択中    {self.current.start} – {self.current.end} f     "
                f"{self.current.length / self.project.fps:.3f} 秒"
            )

    def undo(self):
        fps = self.project.fps
        self.history.undo()
        self.frame = round(self.frame * self.project.fps / fps)
        self.select(-1, -1)
        self.refresh()

    def redo(self):
        fps = self.project.fps
        self.history.redo()
        self.frame = round(self.frame * self.project.fps / fps)
        self.select(-1, -1)
        self.refresh()

    def insert_clip(self, lane, c, head=None):
        return self.edit(
            lambda work: work.tracks[lane].clips.append(c),
            (lane, len(self.project.tracks[lane].clips)),
            head=head,
        )

    def add(self, text=False):
        p = self.project
        i = self.assets.currentRow()
        if not text and i < 0:
            return self.message("先に左の素材を選択してください")
        kind = "text" if text else p.assets[i].kind
        default = dict(text="subtitle", video="video", audio="narration", image="overlay")[kind]
        lane = self.lane
        if lane < 0 or kind not in KINDS[p.tracks[lane].kind]:
            lane = next((n for n, t in enumerate(p.tracks) if t.kind == default), -1)
        if lane < 0:
            lane = next((n for n, t in enumerate(p.tracks) if kind in KINDS[t.kind]), -1)
        if lane < 0:
            return self.message(f"先に「{TITLES[default]}」トラックを追加してください")
        c = Clip(start=self.frame, length=3 * p.fps)
        trimmed = False
        if text:
            c.text = "字幕を入力"
            source = self.current
            if source and not self.timeline.extra and p.tracks[self.lane].kind == "narration":
                asset = p.assets[source.asset]
                if asset.speech is not None:
                    c.text = asset.speech.script
                    c.start, c.length = source.start, source.length
                    trimmed = bool(
                        source.offset or source.length != int(asset.duration * p.fps / source.speed + 1e-6)
                    )
            c.size, c.y = max(12, round(min(p.width, p.height) / 15)), p.height * 0.32
        else:
            c = asset_clip(p, i, self.frame)
        if self.insert_clip(lane, c) and trimmed:
            self.message("トリムされた音声のため、元の台本全体を入れました。字幕を調整してください。")

    def subtitles(self):
        self.autoplay = False
        self.waiting = False
        self.player.pause()
        dialog = self.srt_dialog = SrtDialog(self, Worker)
        dialog.finished.connect(self.srt_finished)
        dialog.open()

    def srt_finished(self):
        self.srt_dialog = None

    def cut(self):
        if not self.current:
            return self.message("分割するクリップを選択してください")
        if not self.current.start < self.frame < self.current.end:
            return self.message("再生ヘッドを選択中のクリップの上（先頭以外）に置いてから分割してください")

        def operation(p):
            clips = p.tracks[self.lane].clips
            c = clips[self.index]
            clips[self.index : self.index + 1] = split(c, self.frame - c.start, p.fps)

        self.edit(operation, (self.lane, self.index + 1))

    def apply_clip(self, action):
        def operation(p):
            clips = p.tracks[self.lane].clips
            clips[self.index] = self.inspector.read(clips[self.index], self.frame, action)

        self.edit(operation)

    def apply_portrait(self, action):
        if not self.current:
            return self.message("立ち絵にする画像クリップを選択してください")
        try:
            value = self.portraits.read(self.current, self.frame, action)
        except ValueError as error:
            return self.warn(error)

        def operation(p):
            p.tracks[self.lane].clips[self.index] = value

        self.edit(operation)

    def show_clip_menu(self):
        for action in self.clip_menu.actions():
            if action.objectName() == "paste_clips":
                enabled = self.copied_clips is not None
            else:
                enabled = self.current is not None
                if action.objectName() == "ripple_delete":
                    enabled = enabled and not self.timeline.extra
            action.setEnabled(enabled)
        self.clip_menu.popup(self.clip_button.mapToGlobal(self.clip_button.rect().bottomLeft()))

    def clip_selection(self):
        if self.current is None:
            return set()
        return self.timeline.extra | {(self.lane, self.index)}

    def extend_selection(self, lane, index):
        selected = self.clip_selection()
        key = (lane, index)
        if key in selected:
            selected.remove(key)
            primary = (self.lane, self.index)
            key = primary if primary in selected else min(selected, default=(lane, -1))
        else:
            selected.add(key)
        self.select(*key)
        self.timeline.extra = selected - {key}
        self.timeline.viewport().update()
        self.message(
            f"{len(selected)} 件を選択中　Ctrl+C でコピー、Ctrl+D で複製"
            if selected
            else "選択を解除しました"
        )

    def copy_clips(self):
        if not self.current:
            return self.message("コピーするクリップを選択してください")
        self.copied_clips = clip_actions.capture(self.project, self.clip_selection())
        self.message(f"{len(self.copied_clips.items)} 件をコピーしました。再生位置に貼り付けできます")

    def paste_clips(self):
        if self.copied_clips is None:
            return self.message("先にクリップをコピーしてください")
        self.place_clips(self.copied_clips, self.frame, self.lane)

    def duplicate_clips(self):
        if not self.current:
            return self.message("複製するクリップを選択してください")
        copied = clip_actions.capture(self.project, self.clip_selection())
        start = copied.duplicate_at
        if start <= copied.start:
            return self.message("切り替え元も一緒に選択して複製してください")
        project = self.project
        proposed, cuts = clip_actions.plan_duplicate(project, copied)
        if cuts and (
            not self.ask(
                f"選択範囲の末尾（{start} f）にそろえると、{cuts} 件の切り替え元が不足します。\n"
                "複製先の該当箇所だけ切り替えなしで配置しますか？\n"
                "切り替えを残すには「いいえ」を選び、同じトラックの切り替え元も一緒に選択してください。"
            )
            or self.project is not project
        ):
            return
        self.place_clips(proposed, start, -1)

    def place_clips(self, copied, start, lane):
        placed = []

        def apply(p):
            placed.extend(clip_actions.place(p, copied, start, lane))

        if self.edit(apply, head=start):
            primary = min(placed, key=lambda pos: self.project.tracks[pos[0]].clips[pos[1]].start)
            self.select(*primary)
            self.timeline.extra = set(placed) - {primary}
            self.message(f"{len(placed)} 件を配置しました　開始 {start} f")

    def ripple_delete(self):
        if not self.current or self.timeline.extra:
            return self.message("詰める区間を指定するクリップを1つ選んでください")
        project = self.project
        start, end = self.current.start, self.current.end
        if self.ask(clip_actions.ripple_prompt(project, start, end)) and self.project is project:
            self.edit(lambda p: clip_actions.ripple(p, start, end), (self.lane, -1), start)

    def delete_clip(self):
        if self.timeline.extra:
            return self.message("削除するクリップを1つ選んでください")
        if self.current:
            self.edit(lambda p: p.tracks[self.lane].clips.pop(self.index), (self.lane, -1))

    def drag(self, lane, index, other, pos, mode):
        def operation(p):
            clips = p.tracks[lane].clips
            c = clips[index]
            if mode == "move":
                c.start = pos
                if lane != other:
                    p.tracks[other].clips.append(clips.pop(index))
            else:
                clips[index] = trim(
                    c, pos - c.start if mode == "left" else 0, c.end - pos if mode == "right" else 0, p.fps
                )

        self.edit(operation, (other, index if other == lane else len(self.project.tracks[other].clips)))

    def add_track(self):
        key = list(TITLES)[self.kind.currentIndex()]
        n = sum(t.kind == key for t in self.project.tracks) + 1
        self.edit(lambda p: p.tracks.insert(0, Track(key, f"{TITLES[key]} {n}")), (0, -1))

    def toggle_track(self, lane):
        self.edit(lambda p: setattr(p.tracks[lane], "muted", not p.tracks[lane].muted))

    def shift(self, delta):
        to = self.lane + delta
        if self.lane >= 0 and 0 <= to < len(self.project.tracks):
            self.edit(lambda p: p.tracks.insert(to, p.tracks.pop(self.lane)), (to, self.index))

    def drop_track(self):
        if self.lane >= 0 and self.ask("このトラックとクリップを外しますか？"):
            self.edit(lambda p: p.tracks.pop(self.lane), (-1, -1))

    def prefix_width(self):
        p = self.project
        short = [360, 540, 720][self.preview_size.currentIndex()]
        return min(p.width, 2 * round(short * p.width / min(p.width, p.height) / 2))

    def show_position(self, index):
        p = self.project
        self.frame = min(86400 * p.fps - 1, max(0, index))
        self.timeline.follow(self.frame)
        with QSignalBlocker(self.position):
            self.position.setValue(self.frame)
        self.clock.setText(timecode(self.frame, p.fps))
        self.duration.setText("/  " + timecode(p.duration, p.fps))
        if self.current and self.current.keys:
            self.inspector.update_pose(self.current, self.frame)

    def seek(self, index):
        self.autoplay = False
        self.waiting = False
        if self.proxy:
            self.player.pause()
        self.show_position(index)
        # Do not issue a second native seek while the first one is decoding.
        # Render paused frames exactly, and reposition the player only on play.
        self.timer.start(75)

    def still(self):
        if self.closing or self.pending or (self.job and self.job.kind not in BACKGROUND):
            return
        p, n, w = self.project, self.frame, self.prefix_width()
        if n >= p.duration:
            self.screen.display(QImage())
            return
        self.launch("静止画", lambda stop, report: self.still_renderer.frame(p, n, w, stop))

    def invalidate(self):
        self.timer.stop()
        self.still_idle.stop()
        if not self.job:
            self.still_renderer.close()
        self.pending = None
        if self.job:
            self.job.stop.set()
        self.autoplay = False
        self.waiting = False
        self.drop_ahead()
        self.drop_proxy()

    @staticmethod
    def remove(path):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # A native decoder may hold the file until released. Retry on exit.
            pass

    def drop_proxy(self):
        if self.proxy:
            self.player.stop()
            self.player.setSource(QUrl())
            self.remove(self.proxy)
            self.proxy = None
            self.proxy_identity = None
            self.proxy_range = None

    def drop_ahead(self):
        if self.ahead:
            self.remove(self.ahead[0])
            self.ahead = None

    def media_status(self, status):
        if self.autoplay and status == QMediaPlayer.MediaStatus.LoadedMedia:
            self.autoplay = False
            self.start_player()
            self.read_ahead()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia and self.proxy_range:
            if self.proxy_range[1] < self.project.duration:
                self.play_on()

    def read_ahead(self):
        """While a section plays, render the next one so playback goes on without a long wait."""
        if not self.proxy_range or self.ahead or self.job:
            return
        last = self.proxy_range[1]
        if last >= self.project.duration:
            return
        self.blocks = blocks = min(MOST_BLOCKS, self.blocks * 2)
        path = Path(self.cache.name) / (uuid4().hex + ".mp4")
        p, w = self.project, self.prefix_width()
        self.launch(
            "先読み",
            lambda stop, report: (
                path,
                self.preview_cache.render_window(p, path, w, last, blocks, stop, report),
            ),
        )

    def play_on(self):
        """The section ended before the end of the timeline: continue with the next one."""
        self.show_position(self.proxy_range[1])
        if self.ahead:
            return self.take_ahead()
        if self.job and self.job.kind == "先読み":
            self.waiting = True
            self.progress.setVisible(True)
            return self.message("続きのプレビューを準備しています…")
        self.play()

    def take_ahead(self):
        path, identity, first, last, peak = self.ahead
        self.ahead = None
        self.waiting = False
        try:
            current = identity == source_identity(self.project)
        except (ValueError, OSError):
            current = False
        if not current or first != self.frame:
            self.remove(path)
            return self.play()
        self.drop_proxy()
        self.use_proxy(path, identity, first, last, peak)

    def use_proxy(self, path, identity, first, last, peak):
        self.proxy, self.proxy_identity, self.proxy_range = path, identity, (first, last)
        whole = (first, last) == (0, self.project.duration)
        self.peak.setText(
            "ピーク   —"
            if peak is None
            else f"ピーク   {peak:.1f} dBFS" + ("" if whole else "（再生区間）")
        )
        self.autoplay = True
        self.player.setSource(QUrl.fromLocalFile(str(path)))

    def video_frame(self, frame):
        if self.proxy and frame.isValid():
            index = self.proxy_range[0] + round(frame.startTime() * self.project.fps / 1_000_000)
            if self.player.isPlaying():
                self.show_position(min(self.project.duration - 1, index))
            elif index != self.frame:
                return
            self.screen.display(frame.toImage())

    def play_state(self, state):
        self.play_btn.setText(
            " Ⅱ 停止 " if state == QMediaPlayer.PlaybackState.PlayingState else " ▷ 再生 "
        )

    def play_error(self, error, text):
        self.message("再生できませんでした   " + text)

    def play(self):
        if not self.project.duration:
            return self.message("クリップを追加してください")
        if self.player.isPlaying():
            self.player.pause()
            return
        if self.waiting:
            return self.message("続きのプレビューを準備しています…")
        if self.frame >= self.project.duration - 1:
            self.show_position(0)
        self.timer.stop()
        if self.job and self.job.kind == "静止画":
            self.job.stop.set()
            self.pending = None
        if self.proxy:
            try:
                changed = not self.proxy.is_file() or (self.proxy_identity != source_identity(self.project))
            except (ValueError, OSError) as error:
                self.invalidate()
                return self.warn(error)
            first, last = self.proxy_range
            if changed or not first <= self.frame < last:
                self.invalidate()
        if not self.proxy:
            # Render from the playhead, one block first. The rest follows while it plays.
            path = Path(self.cache.name) / (uuid4().hex + ".mp4")
            p, w, n = self.project, self.prefix_width(), self.frame
            self.blocks = FIRST_BLOCKS
            self.launch(
                "プレビュー生成",
                lambda stop, report: (
                    path,
                    self.preview_cache.render_window(p, path, w, n, FIRST_BLOCKS, stop, report),
                ),
            )
        else:
            self.start_player()

    def start_player(self):
        position = self.frame - self.proxy_range[0]
        self.player.setPosition(round(position * 1000 / self.project.fps) + (1 if position else 0))
        self.player.play()

    def export(self):
        if not self.project.duration:
            return self.message("クリップを追加してください")
        if not self.confirm_images():
            return
        try:
            area = self.managed()
            result = self.destination("MP4 の書き出し", "動画 (*.mp4)", ".mp4")
            if area is not None:
                area.check()
        except (OSError, ValueError) as e:
            return self.warn(e)
        if result:
            self.clear_export_credits()
            path, overwrite = result
            i = self.quality.currentIndex()
            crf = [17, 21, 26, 20][i]
            rate = self.bitrate.value() if i == 3 else 0
            p = self.project
            self.launch(
                "書き出し",
                lambda stop, report: (
                    path,
                    render.render(
                        p,
                        path,
                        overwrite=overwrite,
                        cancel=stop,
                        progress=report,
                        crf=crf,
                        bitrate=rate,
                        guard=area.check if area is not None else None,
                    ),
                ),
            )

    def confirm_images(self):
        """Ask once, just before publishing, instead of on every image the user adds."""
        pending = render.unconfirmed_images(self.project)
        if not pending:
            return True
        names = "\n".join(f"・{Path(self.project.assets[i].path).name}" for i in pending[:5])
        more = f"\nほか {len(pending) - 5} 件" if len(pending) > 5 else ""
        if not self.ask(
            f"利用条件が未確認の画像が {len(pending)} 件あります。\n{names}{more}\n\n"
            "加工と公開ができることを確認しましたか？「はい」でこれらを確認済みとして記録します。"
        ):
            self.message("書き出しを中止しました。素材の「クレジット」で利用条件を確認できます。")
            return False

        def confirm(p):
            for i in pending:
                p.assets[i].credit = replace(p.assets[i].credit, confirmed=True)

        return self.edit(confirm)

    def busy(self, kind=""):
        active = bool(kind and kind not in BACKGROUND)
        self.header.setDisabled(active)
        self.main.setDisabled(active)
        self.stop.setVisible(active)
        self.progress.setVisible(active)
        if active:
            self.progress.setValue(0)
            self.message(kind + "中…")

    def launch(self, kind, action):
        self.timer.stop()
        self.still_idle.stop()
        if self.job and self.job.kind not in BACKGROUND:
            return
        self.busy(kind)
        if kind not in BACKGROUND:
            self.autoplay = False
            self.waiting = False
            self.player.pause()
        if self.job:
            self.pending = kind, action
            self.job.stop.set()
            return
        if kind != "静止画":
            self.still_renderer.close()
        self.job = Worker(kind, action)
        self.job.percent.connect(self.progress.setValue)
        self.job.finished.connect(self.finished)
        self.job.start()

    def cancel(self):
        self.pending = None
        if self.job:
            self.job.stop.set()
            self.message("中止しています…")

    def finished(self):
        job, self.job = self.job, None
        job.wait()
        job.deleteLater()
        if self.closing:
            return self.close()
        if job.kind == "静止画":
            if job.stop.is_set() or job.error:
                self.still_renderer.close()
            else:
                self.still_idle.start(self.still_renderer.idle_seconds * 1000)
        if job.kind == "先読み":
            self.keep_ahead(job)
        if self.pending:
            request, self.pending = self.pending, None
            return self.launch(*request)
        self.busy()
        if job.kind == "先読み":
            if self.waiting:
                if self.ahead:
                    return self.take_ahead()
                self.waiting = False
                if job.error and not isinstance(job.error, render.Cancelled):
                    return self.warn(job.error)
                return self.message("停止しました")
            return
        if isinstance(job.error, render.Cancelled) or (
            job.stop.is_set() and job.kind in ("静止画", "取り込み", "再リンク")
        ):
            if job.kind != "静止画":
                left = storage.sweep(self.project, self.path)
                self.message(
                    f"中止しました   作業用フォルダを削除できませんでした: {left[0]}"
                    if left
                    else "中止しました"
                )
            return
        if job.error:
            if job.kind == "静止画":
                self.screen.display(QImage())
                self.message(str(job.error))
            else:
                self.warn(job.error)
            return
        if job.kind == "静止画":
            self.screen.display(job.result)
        elif job.kind == "取り込み":
            for a in job.result:
                self.found.pop(a.path, None)
            if self.edit(lambda p: p.assets.extend(job.result)):
                self.assets.setCurrentRow(len(self.project.assets) - len(job.result))
                self.message(f"{len(job.result)}件を取り込みました")
        elif job.kind == "再リンク":
            i, a = job.result
            self.found.pop(a.path, None)

            def link(p):
                require(p.assets[i].kind == a.kind, "同じ種類の素材を選んでください")
                a.credit = replace(p.assets[i].credit, confirmed=False)
                p.assets[i] = a

            if self.edit(link):
                self.message("再リンクしました")
        elif job.kind == "プレビュー生成":
            path, (peak, identity, first, last) = job.result
            self.use_proxy(path, identity, first, last, peak)
            more = "（続きは再生しながら準備します）" if last < self.project.duration else ""
            self.message("プレビューの準備ができました" + more)
        else:
            path, peak = job.result
            self.peak.setText(f"ピーク   {peak:.1f} dBFS" if peak is not None else "ピーク   —")
            self.export_notes = credits.report(self.project)
            _, warnings = self.export_notes
            suffix = f"  ⚠ 要確認 {len(warnings)}件" if warnings else ""
            self.show_notes.setText("概要欄のクレジット" + suffix)
            self.show_notes.show()
            self.message(f"書き出しました   {path}")

    def keep_ahead(self, job):
        result = job.result if job.error is None else None
        if result is None:
            return
        path, (peak, identity, first, last) = result
        if job.stop.is_set() or not self.proxy_range or first != self.proxy_range[1]:
            return self.remove(path)
        self.drop_ahead()
        self.ahead = path, identity, first, last, peak

    def resume_close(self):
        self.close_after_dialog = False
        self.close()

    def closeEvent(self, event):
        if self.close_after_dialog or self.confirming_close:
            event.ignore()
            return
        dialog = self.manga_dialog or self.voice_dialog or self.scene_dialog or self.srt_dialog
        if dialog is not None:
            job = dialog.job
            dialog.reject()  # Without a job this closes it, and the exit check below follows.
            if job is not None:
                # The dialog must stay until its cancelled worker ends. Then come back here.
                self.close_after_dialog = True

                # finished can already be queued. Wait for the dialog's GUI slot to
                # consume the result, even if the thread ended before closeEvent.
                def after_result():
                    if dialog.job is job:
                        QTimer.singleShot(20, after_result)
                    else:
                        self.resume_close()

                QTimer.singleShot(0, after_result)
                event.ignore()
                return
        if not self.closing:
            snapshot = self.project
            self.confirming_close = True
            try:
                if not self.discard():
                    event.ignore()
                    return
                if (
                    self.job
                    and self.job.kind not in BACKGROUND
                    and not self.ask("処理を中止して終了しますか？")
                ):
                    event.ignore()
                    return
                if self.project is not snapshot:
                    self.message("確認中に編集内容が変更されました。もう一度操作してください。")
                    event.ignore()
                    return
            finally:
                self.confirming_close = False
        if self.job:  # The confirmation dialog runs a nested Qt event loop.
            self.closing = True
            self.cancel()
            self.timer.stop()
            self.setDisabled(True)
            event.ignore()
            return
        if self.voice_service.job:
            self.closing = True
            self.timer.stop()
            self.setDisabled(True)
            self.voice_service.engine.cancel()
            event.ignore()
            return
        self.voice_service.shutdown()
        self.closing = True
        self.invalidate()
        self.still_renderer.release()
        self.timeline.overview.close()
        self.cache.cleanup()
        storage.sweep(self.project, self.path)
        event.accept()
