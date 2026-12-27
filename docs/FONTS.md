# 字幕フォントと文字効果

## 同梱フォント

字幕（テロップ）の右側「字幕」タブの「フォント」から選べます。一覧は各書体の見た目で表示されます。「標準」は従来どおり、PC に入っている游ゴシック（なければメイリオ、Noto Sans CJK JP）を太字で使います。

| 表示名 | 雰囲気 | ファイル | 著作権者 |
| --- | --- | --- | --- |
| Dela Gothic One | 極太ゴシック。バラエティ風のテロップ | `fmx/assets/fonts/DelaGothicOne/` | The Dela Gothic Project Authors |
| Zen Kaku Gothic New Black | 太いゴシック。読みやすい見出し | `fmx/assets/fonts/ZenKakuGothicNew/` | The Zen Kaku Gothic Project Authors |
| Zen Maru Gothic Black | 丸ゴシック。やわらかい印象 | `fmx/assets/fonts/ZenMaruGothic/` | The Zen Maru Gothic Project Authors |
| Zen Old Mincho Bold | 明朝。落ち着いた・映画風 | `fmx/assets/fonts/ZenOldMincho/` | The Zen Old Mincho Project Authors |
| Reggae One | 力強い見出し | `fmx/assets/fonts/ReggaeOne/` | The Reggae Project Authors |
| RocknRoll One | ポップ | `fmx/assets/fonts/RocknRollOne/` | The RocknRoll Project Authors |
| Yusei Magic | 手書きマーカー | `fmx/assets/fonts/YuseiMagic/` | The Yusei Magic Project Authors |
| DotGothic16 | ドット（レトロゲーム風） | `fmx/assets/fonts/DotGothic16/` | The DotGothic16 Project Authors |

- すべて [SIL Open Font License 1.1](https://openfontlicense.org/)（OFL）です。各フォルダーにライセンス全文 `OFL.txt` を同梱しています。入手元は Google Fonts の公開リポジトリ（google/fonts の `ofl/` 配下）で、ファイルは改変していません。
- OFL では、書き出した動画・画像・サムネイルを商用で公開・販売できます。動画の中や概要欄へのフォント名の表記は必須ではありません（表記したい場合は「クレジット」の「字幕フォント」タブに入力できます）。
- アプリと一緒にフォントを配る場合は `OFL.txt` を必ず同じ場所に残してください。フォントファイルだけを単体で販売することはできません。フォントを改変して配る場合は名前を変える必要があります（予約フォント名の規定）。
- 文字が書体に無い場合（記号・旧字体など）は、その文字だけ標準フォントで描かれます。

## 文字効果

| 項目 | 内容 | 範囲 |
| --- | --- | --- |
| 文字色 | 文字の塗り | #RRGGBB |
| 縁取り・縁取りの色 | 文字の外側の線。従来の黒い縁取りの色を変えられます | 0〜40 px |
| 影・影の色 | 右下にずらした影。縁取りの形ごと落とします | 0〜40 px |
| 光彩・光彩の色 | 文字の周りをぼんやり光らせます（ネオン風） | 0〜60 px |
| 背景・帯の色 | 文字の後ろの半透明の帯（不透明度は従来どおり約 69%） | #RRGGBB |

- 0 px の効果は描きません。描く順番は 帯 → 光彩 → 影 → 縁取り → 文字 です。
- 「スタイル」で、シンプル・バラエティ・ネオン・やわらか・シネマ・ゲームの組み合わせを入力欄に入れられます。文字サイズと本文は変わりません。「変更を適用」で反映され、「戻す」で取り消せます。
- 解像度を変えると、縁取りと同じく影と光彩の太さも画面の短い辺に合わせて拡大・縮小します。
- プレビューと MP4 書き出しは同じ描画処理を使うため、見た目は一致します。

## 保存形式

フォントや効果を初期値から変えた字幕があるプロジェクトは、ファイルの version が 3 になります。古い FRAMATRIX で開くと「アプリを更新してください」と表示されます。初期値のままの字幕は保存内容が以前と同じで、古い版でも開けます。
