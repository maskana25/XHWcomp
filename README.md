# X用HW動画圧縮（XHWcomp）

動画をX（旧Twitter）投稿向けに再圧縮する、Windows向けの小さなGUIツールです。
CPUのx264ではなくGPUのハードウェアエンコーダを使うため、ビジネスノートPCでも軽く変換できます。

内部では [FFmpeg](https://ffmpeg.org/) を別プロセスとして実行しています。

## 開発のきっかけ

めむくろさんの「[Twitter用に動画変換するやつ](https://cloth.moe/2016_twitter_convert/)」というWindowsアプリを、手軽に動画を再圧縮するツールとして長らく使っていました。特にTwitterへ動画をアップロードする際、ffmpegのパラメータをいちいち調べる必要がなく、そこそこの画質でファイルサイズを抑えられます。この手軽さが一番の利点でした。

一方で、長く使っていると不便さも浮き彫りになってきました。このアプリはGPUの動画エンコード機能をまったく使わない完全CPU処理のため、どこでも動く反面、処理が遅いのです。使えるGPUを自動判別できれば、あるいは手動で設定できるように作られていれば、高速なGPUエンコードを使って、長尺動画でもお手軽に圧縮できたはずです。残念ながらこのアプリはここ数年メンテナンスされていないようで、ソースコードもないため、自身での修正は叶いませんでした。

そこで、昨今流行りのAIの力を借りて、そんなツールを自作してみようと考えたわけです。

## 特徴

- ハードウェアエンコーダ対応
  - NVIDIA NVENC（`h264_nvenc`）
  - Intel QSV（`h264_qsv`）
  - AMD AMF / VCN（`h264_amf`）
  - CPU libx264（フォールバック）
- 「自動」選択では、短いテストエンコードで実際に使えるエンコーダを判定し、NVENC > QSV > AMF > x264 の順に選びます
- 出力は H.264 Highプロファイル / yuv420p / AAC 128kbps ステレオ / faststart付きMP4（fpsはソースを維持）
- 画質は各エンコーダで crf 23 相当が基準です。「詳細設定」で画質値を変更できます（値を上げると小さく・画質低下、下げると大きく・高画質。目安も画面内に表示します）
- オプション: 音声なし、強制30fps化、回転（左90度 / 右90度 / 180度）、720p・512MB制限に収める（Xプレミアム未加入者向け）
- ドラッグ＆ドロップ対応、進捗バー、ログ表示。窓は小さめで、複数並べて同時変換しやすいサイズです。変換中は開始ボタンがキャンセルボタンになります。キャンセル時は不完全な出力ファイルを削除します
- 出力ファイル名は自動で「元ファイル名-Twitter.mp4」（同名があれば「-Twitter(1).mp4」のように連番）

## 動作環境

- Windows 10 / 11（64bit）
- 同梱の `ffmpeg.exe` / `ffprobe.exe`（Release zipに含まれます。アプリと同じフォルダに置いてください）
- ハードウェアエンコードには対応GPUと最新のグラフィックスドライバが必要です
  - NVIDIA: NVENC対応GPU
  - Intel: QSV対応の内蔵GPU（KF型番など内蔵GPUなしのCPUでは使えません）
  - AMD: VCN/VCE対応GPU
  - 対応GPUがない場合は自動でlibx264（CPU）にフォールバックします

## 使い方

1. Releaseページからzipをダウンロードし、任意のフォルダに展開します
2. `XHWcomp.exe` を起動します（`ffmpeg.exe` / `ffprobe.exe` と同じフォルダにあることを確認してください）
3. 動画ファイルをドロップするか「参照」で選びます
4. 必要に応じてオプションとエンコーダを選び、「変換開始」を押します
5. 元ファイルと同じフォルダに「-Twitter.mp4」が出力されます

## 検証状況

| エンコーダ | 状況 |
|---|---|
| NVIDIA NVENC | 実機確認済み（RTX 5070 Ti / RTX 4090） |
| AMD AMF (VCN) | 実機確認済み（Radeon 8065S） |
| Intel QSV | **正常系は未確認**（検証予定。使えない環境でエラー表示になることは確認済み） |
| libx264 | フォールバックとして実装 |

QSV環境で問題が起きた場合は、ログ表示の内容とPCのCPU/GPU型番を添えてIssueで教えてください。

## 注意点

- 入力動画の解像度は偶数ピクセルに切り下げられます（H.264の制約のため）
- フレームレートはソースのfpsを維持します。「強制30fps化」をONにすると、フレームの間引き/複製により30fpsに変換します（Xへの投稿でエラーになる場合などに）
- 変換中は出力先に同名ファイルがあると連番で回避しますが、手動指定した出力先は上書きされます（元ファイルと同じ出力先は警告して止めます）
- 「720p・512MB制限に収める」は短辺720px以下・映像約6Mbps（上限8Mbps）・音声128kbpsで出力します。140秒（2分20秒）を超える動画は警告のみ表示し、変換は続けます（Xプレミアム未加入者は投稿できない場合があります）

## ソースからビルドする方法

必要なもの: Python 3.12、[uv](https://docs.astral.sh/uv/)

```bat
build.bat
```

`build.bat` は専用venv（`.venv-build`）を作り、PySide6-EssentialsとPyInstallerを入れて
`dist\XHWcomp.exe` を生成します。

ffmpegは別途取得します。

```bat
get-ffmpeg.bat
```

gyan.devのrelease essentialsビルドをダウンロードし、`dist\` に
`ffmpeg.exe` / `ffprobe.exe` を配置します。

## ライセンス

- 本アプリ本体: MIT License（`LICENSE` を参照）
- 同梱する `ffmpeg.exe` / `ffprobe.exe`: gyan.dev配布のrelease essentialsビルド（無改変）で、
  GNU General Public License version 3（GPLv3）の下で配布されます。
  詳細は同梱の `FFMPEG-NOTICE.txt`、`LICENSE-FFmpeg.txt`、`README-FFmpeg.txt` を参照してください。
  対応ソースコードは [FFmpeg公式](https://ffmpeg.org/download.html) および
  [ビルド元](https://github.com/GyanD/codexffmpeg) から入手できます。
- 本アプリはffmpeg/ffprobeを別プロセスとして実行するフロントエンドであり、
  GPLはffmpeg/ffprobe自体に適用されます。
- GUIには [PySide6](https://doc.qt.io/qtforpython/)（LGPL）を使用しています。
