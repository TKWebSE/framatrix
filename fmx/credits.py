"""User-entered attribution. No URL lookup or clipboard write without a click."""

from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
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
        url = promo.referral or "【紹介URL未入力・公開前に差し替え】"
        header = f"【広告・アフィリエイト】\n『{promo.title}』  {promo.genre}\n詳しくはこちら\n{url}"
        if promo.work_url and promo.work_url != promo.referral:
            header += f"\n作品ページ  {promo.work_url}"
        if is_amazon(promo.referral):
            # The wording that the Amazon Associates agreement asks for, minus the name.
            header += f"\nAmazonのアソシエイトとして、{AMAZON_NAME}は適格販売により収入を得ています。"
            warnings.append("Amazon アソシエイト表記の公開者名が未入力です")
        entries[header] = None
        if not promo.referral:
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

    def read(self):
        fields = {}
        for key, field in self.fields.items():
            value = field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()
            fields[key] = value.strip()
        credit = Credit(**fields, confirmed=self.confirmed.isChecked())
        validate_credit(credit)
        return credit


class EditCredits(QDialog):
    def __init__(self, owner, index):
        super().__init__(owner)
        self.setWindowTitle("素材のクレジット")
        self.resize(535, 490)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        self.index = index
        p = owner.project
        if index >= 0:
            asset = p.assets[index]
            self.media = CreditForm(asset.credit)
            tabs.addTab(self.media, "選択中の素材")
            layout.addWidget(label(Path(asset.path).name[:55], "panelTitle"))
        self.font = CreditForm(p.font_credit)
        tabs.addTab(self.font, "字幕フォント")
        layout.addWidget(tabs)
        self.status = label("規約 URL と利用条件メモは概要欄に含まれません。", "hint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addWidget(
            row(
                None,
                button("キャンセル", "cancelCredits", self.reject),
                button("反映", "saveCredits", self.apply),
            )
        )

    def apply(self):
        try:
            font = self.font.read()
            if self.index >= 0:
                media = self.media.read()
        except ValueError as error:
            self.status.setText(str(error))
            return

        def edit(p):
            p.font_credit = font
            if self.index >= 0:
                p.assets[self.index].credit = media

        if self.parent().edit(edit):
            self.accept()


class ExportCredits(QDialog):
    def __init__(self, owner, data):
        super().__init__(owner)
        self.setWindowTitle("書き出した動画のクレジット")
        self.resize(580, 480)
        text, warnings = data
        layout = QVBoxLayout(self)
        layout.addWidget(label("概要欄用テキスト", "panelTitle"))
        self.preview = QPlainTextEdit()
        self.preview.setObjectName("creditPreview")
        self.preview.setReadOnly(True)
        self.preview.setPlainText(text)
        self.preview.setPlaceholderText("書き出しに使った素材に公開用の記載がありません。")
        layout.addWidget(self.preview)
        if warnings:
            issues = QPlainTextEdit()
            issues.setObjectName("creditWarnings")
            issues.setReadOnly(True)
            issues.setMaximumHeight(110)
            issues.setPlainText("\n".join(warnings))
            layout.addWidget(label(f"確認が必要な素材  {len(warnings)} 件"))
            layout.addWidget(issues)
        self.status = label("規約への適合は自動判定できません。公開前に内容をご確認ください。", "hint")
        layout.addWidget(self.status)
        copy = button("概要欄用にコピー", "copyCredits", self.copy_text)
        copy.setEnabled(bool(text))
        copy.setAutoDefault(False)
        layout.addWidget(row(None, button("閉じる", "closeCredits", self.accept), copy))

    def copy_text(self):
        QApplication.clipboard().setText(self.preview.toPlainText())
        self.status.setText("概要欄用テキストをコピーしました。")
