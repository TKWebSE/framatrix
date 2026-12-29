# V1 要件と設計

基準は README §2–3、§6（main 388296d4fab8600e5931f961183520171bc7a2d8）。Dev Hub 共通規約は f2a6e89d4a34293fc0db2526fbafc6b4e44647e4 を参照。元 Issue の指定・該当未解決 Issue がない直接依頼のため、工程の記録は PR 用に残す。V2 の音声合成・AI・自動投稿などは対象外。

## 画面と入出力
Windows 11 のローカル処理。素材一覧とプロジェクト設定を左、合成プレビューを中央、選択中のクリップと音量・演出設定を右、操作と時間軸を下に配置。日本語のファイル選択と確認を使う。素材は参照のみ、再リンクは同種で全使用範囲を満たすもの。プロジェクトは *.fmx、出力は *.mp4 に限定。新規・開く・終了時の変更破棄と既存出力の置換に確認を設ける。

Python 3.12 と PySide6 を選定。Qt の標準ダイアログ、タイムライン描画、字幕シェーピング、MP4 再生を単一のデスクトップアプリで扱い、Web サーバー、独自 IPC、ブラウザ権限、外部 API を不要にする。Qt の描画をプレビューと書き出しの両方に使って差を減らす。FFmpeg/ffprobe は別途インストールしたローカル実行ファイルを利用する。起動は python -m fmx。

## 編集データ
fmx.model の dataclass を同名のキーでバージョン付き JSON に保存。以下はコンストラクタの順と主要な既定値。可変の値は個別に生成する。

- Project(version=1, width=1920, height=1080, fps=30, background="#101218", assets=[], tracks=...)。初期は上から subtitle, overlay, video, narration, bgm の5本。Track(kind, name, clips=[], muted=False)。映像・画像を video/overlay、音声を narration/bgm、文字を subtitle に置く。Project.duration は最長終端（フレーム）。テスト用の小解像度も許可（偶数、各軸64〜3840）。同一レーンの重なりは配列の後の要素が手前。分割とトリムで重ね順を変えない。
- Asset(path, kind, duration, width=0, height=0, audio=False) に絶対パス、video/image/audio、秒数（静止画0）、ピクセルと音声有無。クリップは素材の配列添字を保持。
- Clip(asset=None, start=0, length=90, offset=0.0, speed=1.0, text="", ...) 。時間は半開区間 [start,start+length)、素材内の offset は秒。字幕だけ asset=None。x,y は画面中央からのプロジェクト画素、scale=1.0, rotation=0, opacity=1.0, cover=False, brightness=0, contrast=1.0, saturation=1.0, volume=1.0, muted=False, fade_in=0, fade_out=0, transition=0（先行クリップと重なる先頭の切り替え長、フェードと共にフレーム単位）、size=72, color="#ffffff", outline=3, box=True, font=""（同梱フォントのキー、空は標準）, outline_color="#000000", shadow=0, shadow_color="#000000", glow=0, glow_color="#ffffff", box_color="#000000", keys=[], transition_kind="dissolve"（切り替えの種類。model.TRANSITIONS のキー。[TRANSITIONS.md](TRANSITIONS.md)）。字幕の書体と効果は [FONTS.md](FONTS.md)。Key(frame,x,y,scale,opacity) はクリップ内フレーム。端の外側は端値、間は線形。portrait=None は立ち絵の設定 Portrait（fmx/portrait.py、差分画像の素材添字・口パク・まばたき・Motion の一覧）で、映像・オーバーレイの画像クリップだけに付き、版 5 で保存（[PORTRAIT.md](PORTRAIT.md)）。 text_in="", text_out=""（字幕の登場・退場の動き。model.CAPTION_MOTIONS のキー、空はなし。字幕クリップだけ）, text_frames=12（1つの動きのフレーム数、1〜600。版 6 で保存。[CAPTION_MOTION.md](CAPTION_MOTION.md)）。
- model.validate(project) は例外 ValueError で拒否。model.pose(clip, local_frame) は Key。split(clip, local_frame, fps) は左右2つの Clip、trim(clip, left, right, fps) は両端から各フレーム数を除いた Clip、snap(frame, points, threshold) は整数、History(project) の .project, .apply(fn), .undo(), .redo()。apply はコピー上で fn(project) を呼び、検証に成功した変更のみ確定。

## 処理
- fmx.storage の load(path), save(project,path,overwrite=False), local(path) を使用。素材不在でも編集データを復元できる。fmx.media の probe(path) は Asset を返す。パスと引数を検証して許可リストで子プロセスを起動。ネットワーク入力とプレイリストは対象外。
- fmx.render の render(project,path,*,overwrite=False,cancel=None,progress=None) は H.264/AAC を出力。cancel は threading.Event、キャンセルは Cancelled 例外。progress は整数%を1引数で受け取る。画質 crf=20 または bitrate=0（指定時 kbps）をキーワード指定可能。レンダー前に全使用素材を再検証し、一時領域で生成、成功して検証後に確定する。
- FFmpeg でデコードと色調整、QPainter でフレーム単位の座標変換・合成・日本語文字を描画。音声は速度調整、カット、音量・フェード、サンプル単位遅延、ミックス。低解像度の一時 MP4 を同一経路で生成し QtMultimedia で再生。プレビューは10秒区間を再生位置から作り、再生中に次の区間を先読みする。素材はプレビューの表示サイズで読む。編集時はカーソル位置の合成静止画を先に表示し、停止中に読んだ素材の絵を覚えて描き直す（[PREVIEW.md](PREVIEW.md)）。バックグラウンド処理はキャンセル可能にする。
