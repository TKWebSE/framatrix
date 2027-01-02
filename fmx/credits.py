"""User-entered attribution. No URL lookup or clipboard write without a click."""

from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .controls import button, label, row
from .model import Credit, validate_credit
from .portrait import variants

AMAZON = ("amazon.co.jp", "amazon.com", "amzn.to", "amzn.asia", "a.co")
AMAZON_NAME = "【公開者名未入力・公開前に差し替え】"


def is_amazon(url):
    """Compare whole host labels. The URL was validated on input and is never opened."""
    host = urlsplit(url).hostname or ""
    return any(host == name or host.endswith("." + name) for name in AMAZON)


def used(project):
    """Follow track visibility, audio mixing and visual opacity, not library membership."""
    seen = set()
    for track in project.tracks:
        if track.muted:
            continue
        for clip in track.clips:
            index = clip.asset
            visible = any(k.opacity > 0 for k in clip.keys) if clip.keys else clip.opacity > 0
            # A talking character also shows its mouth and eye variants.
            shown = [index] + (variants(clip.portrait) if clip.portrait is not None else [])
            for index in shown:
                if index in seen:
                    continue
                if index is None:
                    if not visible or not clip.text.strip():
                        continue
                    entry = "字幕フォント", project.font_credit
                else:
                    asset = project.assets[index]
                    audible = asset.audio and not clip.muted and clip.volume > 0
                    if not (audible or (asset.kind != "audio" and visible)):
                        continue
                    entry = f"素材 {index + 1}  {Path(asset.path).name}", asset.credit
                seen.add(index)
                yield entry


def report(project):
    entries = {}
    warnings = []
    if project.promotion:
        promo = project.promotion
        name = f"『{promo.title}』  {promo.genre}".rstrip()
        if promo.advert:
            url = promo.referral or "【紹介URL未入力・公開前に差し替え】"
            header = f"【広告・アフィリエイト】\n{name}\n詳しくはこちら\n{url}"
            if promo.work_url and promo.work_url != promo.referral:
                header += f"\n作品ページ  {promo.work_url}"
        else:
            header = f"【作品情報】\n{name}"
            if promo.work_url:
                header += f"\n作品ページ  {promo.work_url}"
        if is_amazon(promo.referral):
            # The wording that the Amazon Associates agreement asks for, minus the name.
            header += f"\nAmazonのアソシエイトとして、{AMAZON_NAME}は適格販売により収入を得ています。"
            warnings.append("Amazon アソシエイト表記の公開者名が未入力です")
        entries[header] = None
        if promo.advert and not promo.referral:
            warnings.append("紹介 URL が未入力です")
    for title, credit in used(project):
        missing = []
        if not credit.notice.strip():
            missing.append("必要表記が未入力")
        if not credit.confirmed:
            missing.append("利用条件が未確認")
        if missing:
            warnings.append(title + "    " + "・".join(missing))
        # Keep the required wording intact. Never publish private notes or local paths.
        fields = [credit.notice.strip(), credit.author.strip(), credit.source.strip()]
        if credit.parent_id.strip():
            fields.append("親作品 ID  " + credit.parent_id.strip())
        block = "\n".join(dict.fromkeys(filter(None, fields)))
        if block:
            entries[block] = None
    return "\n\n".join(entries), warnings


class CreditForm(QWidget):
    def __init__(self, initial):
        super().__init__()
        self.fields = {}
        form = QFormLayout(self)
        for key, title, limit in (
            ("notice", "必要な表記", 2000),
            ("author", "作者名", 160),
            ("source", "出典 URL", 1024),
            ("terms", "規約 URL", 1024),
            ("parent_id", "親作品 ID", 128),
            ("conditions", "利用条件メモ", 2000),
        ):
            if key in ("notice", "conditions"):
                field = QPlainTextEdit()
                field.setMaximumHeight(84)
                field.setPlainText(getattr(initial, key))
                field.setPlaceholderText(f"{limit}文字まで")
            else:
                field = QLineEdit(getattr(initial, key))
                field.setMaxLength(limit * 2)
            field.setAcceptDrops(False)
            if isinstance(field, QPlainTextEdit):
                field.viewport().setAcceptDrops(False)
            self.fields[key] = field
            field.setObjectName(key)
            form.addRow(title, field)
        self.confirmed = QCheckBox("自分で利用条件を確認しました")
        self.confirmed.setObjectName("confirmed")
        self.confirmed.setChecked(initial.confirmed)
        form.addRow(self.confirmed)

        for field in self.fields.values():
            field.textChanged.connect(self.invalidate)

    def invalidate(self):
        self.confirmed.setChecked(False)

    def load(self, credit):
        for key, field in self.fields.items():
            value = getattr(credit, key)
            if isinstance(field, QPlainTextEdit):
                field.setPlainText(value)
            else:
                field.setText(value)
        self.confirmed.setChecked(credit.confirmed)

    def read(self, *, validate=True):
        fields = {}
        for key, field in self.fields.items():
            value = field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()
            fields[key] = value.strip()
        credit = Credit(**fields, confirmed=self.confirmed.isChecked())
        if validate:
            validate_credit(credit)
        return credit


class Summary(QWidget):
    def __init__(self, editing):
        super().__init__()
        layout = QVBoxLayout(self)
        if editing:
            layout.addWidget(label("タイムラインで使用中の素材（コピー対象外）", "panelTitle"))
            self.inventory = QPlainTextEdit()
            self.inventory.setReadOnly(True)
            self.inventory.setMaximumHeight(90)
            self.inventory.setPlaceholderText("使用中の素材がありません。")
            layout.addWidget(self.inventory)
        layout.addWidget(label("概要欄用テキスト", "panelTitle"))
        self.preview = QPlainTextEdit()
        self.preview.setObjectName("creditPreview")
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("公開用の記載がありません。")
        layout.addWidget(self.preview, 1)
        self.issues = QPlainTextEdit()
        self.issues.setObjectName("creditWarnings")
        self.issues.setReadOnly(True)
        self.issues.setMaximumHeight(92)
        self.warning_label = label("")
        layout.addWidget(self.warning_label)
        layout.addWidget(self.issues)
        self.status = label("", "hint")
        self.status.setWordWrap(True)
        self.copy = button("概要欄用にコピー", "copyCredits", self.copy_text)
        self.copy.setAutoDefault(False)
        layout.addWidget(row(self.status, None, self.copy))

    def show_report(self, data):
        text, warnings = data
        self.preview.setPlainText(text)
        self.warning_label.setText(f"確認が必要な項目  {len(warnings)} 件（コピー対象外）")
        self.issues.setPlainText("\n".join(warnings))
        self.issues.setVisible(bool(warnings))
        self.copy.setEnabled(bool(text))
        self.status.setText("規約への適合は自動判定できません。")

    def copy_text(self):
        QApplication.clipboard().setText(self.preview.toPlainText())
        self.status.setText("概要欄用テキストをコピーしました。")


class EditCredits(QDialog):
    def __init__(self, owner, index):
        super().__init__(owner)
        self.setWindowTitle("プロジェクトのクレジット")
        self.resize(670, 580)
        p = owner.project
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.summary = Summary(True)
        self.tabs.addTab(self.summary, "編集中の概要欄")
        self.drafts = {}
        self.index = -1
        if p.assets:
            page = QWidget()
            box = QVBoxLayout(page)
            self.selector = QComboBox()
            self.selector.setAccessibleName("表記を編集する素材")
            self.selector.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            for i, asset in enumerate(p.assets):
                self.selector.addItem(f"素材 {i + 1}  {Path(asset.path).name}")
            self.index = max(0, index)
            self.selector.setCurrentIndex(self.index)
            self.media = CreditForm(p.assets[self.index].credit)
            box.addWidget(self.selector)
            box.addWidget(self.media)
            self.tabs.addTab(page, "素材ごとの表記")
            self.selector.currentIndexChanged.connect(self.select)
        self.font = CreditForm(p.font_credit)
        self.tabs.addTab(self.font, "字幕フォント")
        layout.addWidget(self.tabs)
        self.status = label("", "hint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addWidget(
            row(
                None,
                button("閉じる（変更を破棄）", "cancelCredits", self.reject),
                button("反映", "saveCredits", self.apply),
            )
        )
        self.tabs.currentChanged.connect(self.refresh)
        self.refresh()

    def select(self, index):
        self.drafts[self.index] = self.media.read(validate=False)
        self.index = index
        self.media.load(self.drafts.get(index, self.parent().project.assets[index].credit))

    def changes(self):
        if self.index >= 0:
            self.drafts[self.index] = self.media.read(validate=False)
        changes = {}
        for index, credit in self.drafts.items():
            try:
                validate_credit(credit)
            except ValueError as e:
                raise ValueError(f"素材 {index + 1}  {e}") from None
            if credit != self.parent().project.assets[index].credit:
                changes[index] = credit
        return self.font.read(), changes

    def refresh(self):
        self.status.setText("「反映」で編集内容を確定します。規約 URL と利用条件メモはコピーしません。")
        if self.tabs.currentIndex() != 0:
            return
        p = self.parent().project
        try:
            font, changes = self.changes()
        except ValueError as e:
            self.summary.inventory.clear()
            self.summary.show_report(("", [str(e)]))
            self.status.setText("入力内容を修正してください。")
            return
        assets = list(p.assets)
        for i, credit in changes.items():
            assets[i] = replace(assets[i], credit=credit)
        preview = replace(p, assets=assets, font_credit=font)
        self.summary.inventory.setPlainText("\n".join(title for title, _ in used(preview)))
        self.summary.show_report(report(preview))
        if changes or font != p.font_credit:
            self.status.setText("未反映の変更を含むプレビューです。「反映」で編集内容を確定します。")

    def apply(self):
        try:
            font, changes = self.changes()
        except ValueError as error:
            self.status.setText(str(error))
            return

        def edit(p):
            p.font_credit = font
            for i, credit in changes.items():
                p.assets[i].credit = credit

        if (not changes and font == self.parent().project.font_credit) or self.parent().edit(edit):
            self.accept()


class ExportCredits(QDialog):
    def __init__(self, owner, data):
        super().__init__(owner)
        self.setWindowTitle("書き出した動画のクレジット")
        self.resize(610, 480)
        layout = QVBoxLayout(self)
        layout.addWidget(label("書き出し完了時の概要欄", "panelTitle"))
        summary = Summary(False)
        summary.show_report(data)
        layout.addWidget(summary)
        layout.addWidget(row(None, button("閉じる", "closeCredits", self.accept)))
