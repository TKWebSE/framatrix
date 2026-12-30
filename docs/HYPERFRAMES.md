# 「点から曲線へ」を動画素材にする（試験版）

[Issue #97](https://github.com/TKWebSE/framatrix/issues/97) の検証用です。3つの点から二次ベジェ曲線を描く過程を、10秒ずつ3段階で解説します。HTML・CSS・JavaScript は自作で、外部画像、外部フォント、音源、生成 API を使いません。出力は無音の横動画です。FRAMATRIX では普通の MP4 として分割や字幕追加ができます。図中の点や文字は映像の一部です。

## 既に MP4 がある場合

通常起動で「＋ 取り込み」から MP4 を選び、「＋ タイムラインに配置」を押します。HTML は取り込みません。既存の FFmpeg で再出力できます。以下の試験機能や Node は不要です。

## 試験ボタンを使う場合

ネットワークアダプターを外した使い捨ての仮想マシンなど、外部に接続できず、個人用ファイルや認証情報、共有ドライブを持たない環境が対象です。アプリ自身はネットワークや端末の設定を変更しません。Windows 実機での確認は未了です。

1. [通常のセットアップ](WINDOWS.md) に加えて Node.js 22.19 以上、Chrome または Chromium、FFmpeg と ffprobe を用意します。Chrome のサンドボックスが起動できること、日本語のシステムフォントがあることを確認します。試験用の新しい作業コピーを使用してください。
2. 準備時だけ公式 npm レジストリから依存を取得できます。リポジトリ直下から次を実行します。npm ci は対象フォルダー内の node_modules を再構成します。既存の作業フォルダーで実行しないでください。キャッシュが揃っていれば --offline を追加できます。

   ```powershell
   npm ci --prefix examples/hyperframes --ignore-scripts --no-audit --no-fund
   ```

3. 外部ネットワークのない試験環境で、信頼できる実行ファイルの場所を指定します。以下の Windows のパスは例です。設定は起動用シェルだけに適用します。

   ```powershell
   $env:FMX_HF_NODE = 'C:\Program Files\nodejs\node.exe'
   $env:FMX_HF_BROWSER = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
   $env:FMX_HYPERFRAMES = '1'
   .\FRAMATRIX.cmd
   ```

4. 左側の「＋ HyperFrames 図解（試験）」を押し、[サンプル](../examples/hyperframes/curve/index.html) の index.html と新しい MP4 の保存先を選びます。下部の進捗と「中止」を使えます。完了すると素材一覧に追加されるので、配置したい位置を選んで「＋ タイムラインに配置」を押します。取り込みを取り消しても保存した MP4 は残ります。再編集には同じファイルが必要です。

## 実行境界

- 明示的に有効にしない限りボタンを追加しません。自動インストールや npx は使いません。CLI の配備先と実行ファイルは利用者が管理する信頼境界です。インストール後の全依存ファイルの改ざん検出機能はありません。
- HTML は任意コードを含み得ます。読み込みはローカルの通常ファイルに限り、改行を統一して検証した同梱版のバイト列だけを新しい作業ディレクトリに書きます。別の HTML、隣接ファイル、外部 URL、ジャンクション、リンクを渡しません。HTML 内の CSP は外部リソースを禁止します。
- ローカルの CLI を引数配列で実行します。ブラウザーのサンドボックスを必須にして、外部ファイル参照を拒否し、プロファイル、作業場所、環境変数を分離します。HYPERFRAMES_NO_TELEMETRY と DO_NOT_TRACK は 1、更新確認、自動導入と任意パッケージの導入も無効です。CLI は描画のためループバックで通信します。
- Qt で実行中の非ループバックインターフェースが見える場合は停止します。列挙と定期確認はファイアウォールの代わりにはなりません。実行中の再接続を避け、隔離環境の外では使わないでください。
- 1ワーカー、描画上限600秒、完成した動画は128 MiB以下。中止時は Windows で taskkill /T、Linux でプロセスグループ停止を試みます。切り離された子プロセスの回収と作業領域全体の容量制限は未保証です。検査中の中止は検査終了後、保存確定前に反映します。
- 出力は一時ファイル上で ffprobe による単一 H.264 映像・寸法・時間・レートの確認と FFmpeg による900フレームの全復号を通してから新規作成します。編集中の原本、既存出力、同名競合を上書きしません。

## 計測と残課題

Linux x64、Node.js 24.22.3、HyperFrames 0.10.82、Chromium 156.0.8078.79、FFmpeg 7.1.5。低優先度で論理 CPU 1個に制限。公式 CLI に次の引数を指定し、短い試験は --end 1 を追加しました。実験用の隔離コピーで実行し、追跡中のプロジェクトには作業用ファイルを含めません。

```text
render scene --output curve.mp4 --refuse-outside-files --no-best-effort --workers 1 --no-browser-gpu --low-memory-mode --fps 30 --browser-timeout 12
```

| 試験 | 映像 | 音声 | バイト数 | 時間 |
| --- | --- | --- | ---: | ---: |
| 先行試験 | 1秒・30フレーム | なし | 80,357 | CLI 12.0秒 |
| 本編 | 30秒・900フレーム | なし | 1,805,708 | CLI 157.5秒、計測込み163.6秒 |
| FRAMATRIX 再出力 | 30秒・900フレーム | AAC、ピーク −∞ dB | 965,951 | 45.11秒 |

- すべて H.264、1920×1080、30 fps、yuv420p。Qt オフスクリーンでアプリを起動し、通常の取り込み→配置→プレビュー再生→600フレームで分割→戻す・やり直す→日本語字幕追加→保存・再読込→高画質 MP4 書き出しを実施。再出力の50、470、785、899フレームで図と日本語を目視確認しました。
- 初回は Chromium の外向き IPv6 到達性確認が経路なしで失敗。全尺では IPv6・UDP 等の制限と Chromium の名前解決制限・ループバックの無効プロキシを併用し、strace で観測した IP 通信先は 127.0.0.1 のみでした。npm ci --offline はキャッシュから成功しました。物理的なネットワーク切断試験は未実施です。
- この Linux ホストでは Chromium のサンドボックスが起動できず、単独 CLI の実験は公式 CLI の自動フォールバックで動きました。アプリ内ではフォールバックを禁止しています。新ボタンから実 CLI で生成完了までの一貫試験、ネットワークを無効にした Windows、実機での中止・子プロセス終了、独立レビューは未確認です。ボタンからの成功経路は模擬実行、未導入時の拒否は実画面で確認しました。
- 再検査は `python -m pytest -q tests/test_hyperframes.py tests/test_security.py::test_no_network_remote_ipc_or_shell_entry_points` で行えます。CI に npm、Chromium、外部素材の取得は追加していません。

### SHA-256（この測定時の値）

| 対象 | SHA-256 |
| --- | --- |
| HTML（LF） | `942a614f5e0d66af51e833c13dbe9677e75f5de01db02c016e053445c769e1bb` |
| 本編 | `ff38ab3c8f2877c6c8f08ee550c0909b052cc0d433e14e9314ae991a91a47eeb` |
| 再出力 | `b5a4c12e63c67d905f96734f99c9a3afc966152e2fd09e40fdd5b879338f985e` |

### 依存とライセンス

[公式 FAQ](https://github.com/heygen-com/hyperframes/blob/main/docs/faq.mdx) と [Apache-2.0](https://github.com/heygen-com/hyperframes/blob/main/LICENSE) を確認しました。ローカル描画のみで、クラウドやアカウントを使用しません。[固定した依存一覧](../examples/hyperframes/package-lock.json) に版・取得元・integrity・宣言ライセンスがあります。Linux で導入した78パッケージは MIT 58、Apache-2.0 10（CLI を含む）、ISC 6、BSD-3-Clause 2、CC0-1.0 1、LGPL-3.0-or-later 1（sharp の libvips）です。OS により任意依存が異なります。

CLI、依存パッケージ、ブラウザー、フォント、Node.js、FFmpeg の本体はこの変更に同梱しません。各配布元のライセンス・NOTICE・第三者表示は削除しないでください。将来の再配布ではバンドル済みコードを含めた各ライセンス、著作権表示、ソース提供義務、FFmpeg のビルド条件を別途確認する必要があります。
