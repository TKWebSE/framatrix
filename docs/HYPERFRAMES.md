# 「点から曲線へ」を動画素材にする（試験版）

[Issue #97](https://github.com/TKWebSE/framatrix/issues/97) の検証用です。3つの点から二次ベジェ曲線を描く過程を、10秒ずつ3段階で解説します。HTML・CSS・JavaScript は自作で、外部画像、外部フォント、音源、生成 API を使いません。出力は無音の横動画です。FRAMATRIX では普通の MP4 として分割や字幕追加ができます。図中の点や文字は映像の一部です。

## 既に MP4 がある場合

通常起動で「＋ 取り込み」から MP4 を選び、「＋ タイムラインに配置」を押します。HTML は取り込みません。既存の FFmpeg で再出力できます。以下の試験機能や Node は不要です。

<a id="vm-test"></a>

## 専用 VM での検証手順

未確認の工程は、保護されたブラウザーで試験ボタンから HTML を描画し、できた MP4 をそのまま編集・保存・再出力する一連の操作です。以前の単独 CLI の計測と区別して記録してください。

ネットワークアダプターを取り外した使い捨ての仮想マシンで、外部に接続できず、個人用ファイルや認証情報、共有ドライブを持たない環境が対象です。アプリ自身はネットワークや端末の設定を変更しません。Windows 実機での確認は未了です。

1. [Windows の必要環境](WINDOWS.md) と Node.js 22.19 以上、Chrome または Chromium、日本語のシステムフォント、検証用の新規作業コピーと専用の .venv を準備済みの VM イメージを使います。VM を停止した状態で、仮想 NIC、共有フォルダー、クリップボード共有、ホストのドライブ転送を外します。スナップショットを作成し、VM 内の一般ユーザーで起動します。
2. OS に合う事前取得済みの依存とキャッシュを使います。新規コピーのリポジトリ直下から次を実行します。npm ci は対象フォルダー内の node_modules を再構成します。キャッシュが足りない場合は中断してください。検証中の VM をネットワークに接続しないでください。

   ```powershell
   npm ci --offline --prefix examples/hyperframes --ignore-scripts --no-audit --no-fund
   ```

3. ハイパーバイザーでネットワークの割り当てがないことを確認し、次の事前検査を実行します。通常の Windows セットアップはオンライン取得を伴うため、この段階では実行しません。

   ```powershell
   .\.venv\Scripts\python.exe -c "from fmx.hyperframes import offline, template, SAMPLE; template(SAMPLE); raise SystemExit(0 if offline() else 1)"
   if ($LASTEXITCODE -ne 0) { throw '隔離条件または HTML の照合に失敗しました' }
   ```

4. VM 内の信頼できる実行ファイルの場所を指定します。以下の Windows のパスは例です。設定は起動用シェルだけに適用します。FMX_HF_ISOLATED は隔離済みという利用者の明示確認です。この値を設定しても通信は遮断されません。普段の PC では設定しないでください。

   ```powershell
   $env:FMX_HF_NODE = 'C:\Program Files\nodejs\node.exe'
   $env:FMX_HF_BROWSER = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
   $env:FMX_HF_ISOLATED = 'network-disabled-vm'
   $env:FMX_HYPERFRAMES = '1'
   .\FRAMATRIX.cmd
   ```

5. 新規プロジェクトを1920×1080・30 fps にします。次の各試験では、左側の「＋ HyperFrames 図解（試験）」を押し、[サンプル](../examples/hyperframes/curve/index.html) の index.html と MP4 の保存先を選びます。

### 合否の確認

作業前に VM 内の空のローカルフォルダーを確保します。以下では生成先を `curve.mp4`、編集後の出力先を `edited.mp4` とします。個人のファイルや既存のプロジェクトは使いません。

1. **起動と中止**　まず新規の別名で生成を開始します。実行中の Chromium レンダラーについて、VM 内のプロセス監視でサンドボックスの制限付きトークンが有効か確認します。保護が確認できない場合は中止し、設定を緩めず未確認と記録します。「中止」後に試験用の Node、Chrome、FFmpeg が残らず、完成ファイルも素材登録もないことを確認します。
2. **生成と保護**　別の新規ファイルに生成し、素材が1件だけ増えることを確認します。編集前に原本の SHA-256 を記録します。既存ファイルへの生成は拒否されることを、試験用のダミー MP4 と `Get-FileHash` で確認します。描画中は外部接続がなく、通信先がループバックだけであることを記録します。
3. **編集**　再生位置を先頭にして「＋ タイムラインに配置」を押し、600フレームで分割して「戻す」「やり直す」を試します。754フレームから3秒間の「二次ベジェ曲線」という字幕を重ね、別名保存と再読込後に再生します。既存の「MP4 書き出し」で新規の `edited.mp4` を作ります。
4. **出力検査**　リポジトリ直下で次を実行します。パスは VM 内の試験用フォルダーに合わせます。先に採った原本の SHA-256 と編集後の原本の値が一致すること、再出力の字幕が785フレームで表示され899フレームで消えていることも確認します。

   ```powershell
   $src = 'C:\FMX-test\curve.mp4'
   $out = 'C:\FMX-test\edited.mp4'
   .\.venv\Scripts\python.exe -c "from pathlib import Path; import sys; from fmx.hyperframes import verify, verify_pts; verify(Path(sys.argv[1])); verify_pts(Path(sys.argv[2]))" $src $out
   if ($LASTEXITCODE -ne 0) { throw '生成素材または出力の時刻検査に失敗しました' }
   ffprobe -v error -show_entries format=duration:stream=codec_name,width,height,nb_frames,avg_frame_rate -of compact $out
   if ($LASTEXITCODE -ne 0) { throw '出力形式の検査に失敗しました' }
   ffmpeg -v error -xerror -i $out -f null -
   if ($LASTEXITCODE -ne 0) { throw '出力を復号できませんでした' }
   ffmpeg -hide_banner -i $out -vn -af astats -f null - 2>&1 | Select-String 'Peak level dB'
   Get-FileHash -Algorithm SHA256 -Path $src,$out
   ```

   合格条件は両方とも H.264、1920×1080、30 fps、30秒、900フレーム、先頭から等間隔の表示時刻です。生成素材は音声トラックなし、編集後は無音の AAC（Peak level dB が -inf）です。追加の音源は使いません。
5. **終了**　アプリ終了後も試験プロセスが残らないことを確認します。対象コミット、各ツールの版、隔離状態・保護の確認方法、中止・競合・編集結果、出力ハッシュだけを記録して VM を停止します。本人の PC や通常環境の設定は変更しません。

## 実行境界

- 機能の有効化と隔離環境の確認の両方を指定した場合にだけボタンを表示し、実行直前にも両方を検査します。自動インストールや npx は使いません。CLI の配備先と実行ファイルは利用者が管理する信頼境界です。インストール後の全依存ファイルの改ざん検出機能はありません。
- HTML は任意コードを含み得ます。読み込みはローカルの通常ファイルに限り、改行を統一して検証した同梱版のバイト列だけを新しい作業ディレクトリに書きます。別の HTML、隣接ファイル、外部 URL、ジャンクション、リンクを渡しません。HTML 内の CSP は外部リソースを禁止します。
- ローカルの CLI を引数配列で実行します。ブラウザーのサンドボックスを必須にして、外部ファイル参照を拒否し、プロファイル、作業場所、環境変数を分離します。HYPERFRAMES_NO_TELEMETRY と DO_NOT_TRACK は 1、更新確認、自動導入と任意パッケージの導入も無効です。CLI は描画のためループバックで通信します。
- Qt でループバック以外のインターフェースが見える場合は、未接続でも拒否します。列挙が空の場合も拒否します。列挙と定期確認はファイアウォールの代わりにはなりません。実行中の再接続を避け、隔離環境の外では使わないでください。
- 1ワーカー、描画上限600秒、完成した動画は128 MiB以下。作業領域全体の容量制限はありません。検査中の中止は検査終了後、保存確定前に反映します。
- Windows では CLI 起動前に待機用プロセスを専用 Job Object に登録します。登録できなければ起動しません。エディターが所有するハンドルを閉じると、先に CLI が終了していてもジョブ内の子孫を終了させます。Linux では終了した親の PID を回収する前に、同じプロセスグループの残存プロセスを終了させます。Linux で別セッションに離脱したプロセスや、エディター自体が強制終了した場合の回収は保証できません。試験後は仮想マシンを終了してください。
- 出力は一時ファイル上で ffprobe による単一 H.264 映像・寸法・時間・レートの確認と FFmpeg による900フレームの全復号を通してから新規作成します。映像の各フレームの整数 PTS と time_base を使い、先頭が0秒で全900フレームが厳密に1/30秒間隔になることも検査します。編集中の原本、既存出力、同名競合を上書きしません。

## 再検証結果

[397bc64 の CI](https://github.com/TKWebSE/framatrix/actions/runs/52768128622) は Windows 510件成功・5件スキップ、Ubuntu 508件成功・7件スキップです。CI はテスト用の子プロセスで終了処理を検査します。Windows では Job Object への登録失敗時に CLI が起動しないことも検査します。実ブラウザーの描画は CI の対象外です。

- 同じコミットの Linux 環境で Qt が非ループバックを2件検出し、隔離の事前判定は不合格でした。この環境では生成を実行していません。下記の過去の素材を再利用しました。
- 既存の30秒素材と字幕入り再出力の各900フレームの表示時刻を再検査しました。通常起動の Qt で素材のコピーを取り込み、90フレームで分割、取り消し・やり直し、後半の削除、日本語字幕追加、保存・再読込、再生を経て、先頭3秒を再出力しました。640×360、H.264、30 fps、90フレーム、無音 AAC、42,498バイト。素材の SHA-256 は変わらず、対象プロセスの strace で IP 接続や Node・Chromium の起動は観測されませんでした。

## 先行した単独 CLI の計測と残課題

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
- この Linux ホストでは Chromium のサンドボックスが起動できず、単独 CLI の実験は公式 CLI の自動フォールバックで動きました。アプリ内ではフォールバックを禁止しています。新ボタンから実 CLI で生成完了までの一貫試験、ネットワークを無効にした Windows、実機での中止・子プロセス終了、修正後の独立再レビューは未確認です。ボタンからの成功経路は模擬実行、未導入時の拒否は実画面で確認しました。
- 追加検証では上記の本編と再出力で全900フレームの PTS が一致しました。16×16 の合成素材を使い、30秒・平均30 fps・900フレームを保ったまま1フレームだけを1/60秒遅らせた可変フレームレート動画は拒否しました。子プロセス回収の回帰試験は短い Python プロセスを使い、親の先行終了と処理中の中止を再現します。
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
