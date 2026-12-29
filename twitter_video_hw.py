# -*- coding: utf-8 -*-
"""X用HW動画圧縮
Intel QSV / AMD AMF(VCN) / NVIDIA NVENC / libx264 対応。
ffmpeg.exe / ffprobe.exe を同フォルダかPATHに置いてください。
"""
import html, shutil, subprocess, sys
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout,
    QLabel, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QRadioButton, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)

ENCODERS = [
    ("auto", "自動（NVENC > QSV > AMF > x264）"),
    ("h264_nvenc", "NVIDIA NVENC"),
    ("h264_qsv", "Intel QSV"),
    ("h264_amf", "AMD AMF (VCN)"),
    ("libx264", "CPU libx264"),
]
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def find_tool(name):
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).parent
    for cand in (here / f"{name}.exe", here / name):
        if cand.exists():
            return str(cand)
    return shutil.which(name)


def encoder_works(ffmpeg, enc, holder=None):
    """短いテストエンコードで実際に使えるか判定する。"""
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
           "-f", "lavfi", "-i", "color=black:s=320x240:r=30:d=0.2",
           "-frames:v", "5", "-c:v", enc, "-f", "null", "-"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW)
        if holder is not None:
            holder.proc = proc
        try:
            return proc.wait(timeout=10) == 0
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return False
    except Exception:
        return False


def detect_encoder(ffmpeg, holder=None):
    for enc in ("h264_nvenc", "h264_qsv", "h264_amf"):
        if holder is not None and holder.cancelled:
            break
        if encoder_works(ffmpeg, enc, holder):
            return enc
    return "libx264"


def build_command(ffmpeg, src, dst, encoder, mute=False, force30=False,
                  rotate=0, quality=23, limit720=False):
    vf = []
    if rotate == 90:
        vf.append("transpose=1")
    elif rotate == -90:
        vf.append("transpose=2")
    elif rotate == 180:
        vf.append("hflip,vflip")
    if limit720:
        # 短辺を720px以下に（縦横比維持・偶数化・拡大はしない）
        vf.append("scale=w='if(gt(iw,ih),-2,trunc(min(iw,720)/2)*2)'"
                  ":h='if(gt(iw,ih),trunc(min(ih,720)/2)*2,-2)'")
    else:
        vf.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    if force30:
        vf.append("fps=30")
    vf.append("format=yuv420p")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", str(src),
           "-vf", ",".join(vf)]

    q = str(int(quality))
    if encoder == "h264_nvenc":
        cmd += ["-c:v", "h264_nvenc", "-preset", "p5"]
        if not limit720:
            cmd += ["-cq", q]
        cmd += ["-profile:v", "high"]
    elif encoder == "h264_qsv":
        cmd += ["-c:v", "h264_qsv", "-preset", "medium"]
        if not limit720:
            cmd += ["-global_quality", q]
        cmd += ["-profile:v", "high"]
    elif encoder == "h264_amf":
        cmd += ["-c:v", "h264_amf", "-quality", "quality"]
        if not limit720:
            cmd += ["-qp_i", q, "-qp_p", q]
        cmd += ["-profile:v", "high"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "medium"]
        if not limit720:
            cmd += ["-crf", q]
        cmd += ["-profile:v", "high"]
    if limit720:
        # Xプレミアム未加入者の512MB制限向け: 映像約6Mbps（上限8Mbps）
        cmd += ["-b:v", "6M", "-maxrate", "8M", "-bufsize", "12M"]
    if mute:
        cmd += ["-an"]
    else:
        cmd += ["-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    cmd += ["-movflags", "+faststart", "-progress", "pipe:1",
            "-nostats", str(dst)]
    return cmd


def probe_duration(ffprobe, src):
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(src)],
            capture_output=True, text=True, timeout=15,
            creationflags=CREATE_NO_WINDOW)
        return float(r.stdout.strip())
    except Exception:
        return 0.0


class DetectThread(QThread):
    done = Signal(str)

    def __init__(self, ffmpeg, enc=None):
        super().__init__()
        self.ffmpeg, self.enc = ffmpeg, enc
        self.proc = None
        self.cancelled = False

    def run(self):
        if self.enc:
            result = self.enc if encoder_works(self.ffmpeg, self.enc, self) else ""
        else:
            result = detect_encoder(self.ffmpeg, self)
        # 終了時のキャンセルでは、閉じた後に変換を始めないよう空を返す
        self.done.emit("" if self.cancelled else result)

    def cancel(self):
        self.cancelled = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class ConvertThread(QThread):
    progress = Signal(int)
    log = Signal(str)
    done = Signal(str, str)  # 状態: "success" / "error" / "cancelled"

    def __init__(self, cmd, duration, dst=None, src=None):
        super().__init__()
        self.cmd, self.duration, self.proc = cmd, duration, None
        self.dst = Path(dst) if dst else None
        self.src = Path(src) if src else None
        # 変換前からあったファイルは、キャンセル時に消さない
        self.dst_existed = bool(self.dst and self.dst.exists())
        self.cancelled = False

    def run(self):
        if self.cancelled:
            self.done.emit("cancelled", "キャンセルしました")
            return
        self.log.emit(" ".join(f'"{c}"' if " " in c else c for c in self.cmd))
        self.proc = subprocess.Popen(
            self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW)
        if self.cancelled:
            self.proc.terminate()
        tail = []
        for line in self.proc.stdout:
            line = line.strip()
            if line.startswith("out_time_ms=") and self.duration > 0:
                try:
                    sec = int(line.split("=")[1]) / 1_000_000
                    self.progress.emit(min(100, int(sec / self.duration * 100)))
                except ValueError:
                    pass
            elif line and not line.startswith(("frame=", "fps=", "bitrate=",
                                               "total_size=", "out_time",
                                               "dup_frames=", "drop_frames=",
                                               "speed=", "progress=")):
                tail.append(line)
        rc = self.proc.wait()
        if self.cancelled:
            self._remove_partial()
            self.done.emit("cancelled", "キャンセルしました")
        elif rc == 0:
            self.progress.emit(100)
            self.done.emit("success", "変換完了")
        else:
            self.done.emit("error",
                           "\n".join(tail[-15:]) or f"ffmpeg終了コード {rc}")

    def _remove_partial(self):
        # 今回の変換で生成中だった出力先だけを消す
        if not self.dst or self.dst_existed or not self.dst.exists():
            return
        try:
            if self.src and self.dst.resolve() == self.src.resolve():
                return
        except OSError:
            return
        try:
            self.dst.unlink()
        except OSError:
            pass

    def cancel(self):
        self.cancelled = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("X用HW動画圧縮")
        self.setAcceptDrops(True)
        self.ffmpeg, self.ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
        self.src = None
        self.thread = None
        self.closing = False
        self._build_ui()
        if self.ffmpeg:
            self._log(f"ffmpeg: {self.ffmpeg}")
        if self.ffprobe:
            self._log(f"ffprobe: {self.ffprobe}")
        if not self.ffmpeg:
            QMessageBox.warning(self, "ffmpegが見つかりません",
                "ffmpeg.exe をこのアプリと同じフォルダに置くか、PATHを通してください。")

    def _build_ui(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        left = layout

        g = QGroupBox("元ファイル（参照をクリックするか、ここにファイルをドロップ）")
        gl = QVBoxLayout(g)
        self.src_label = QLabel("未選択")
        self.src_label.setWordWrap(True)
        btn = QPushButton("参照")
        btn.clicked.connect(self.pick_src)
        gl.addWidget(self.src_label)
        gl.addWidget(btn)
        left.addWidget(g)

        g = QGroupBox("出力ファイル")
        gl = QVBoxLayout(g)
        self.dst_label = QLabel("自動（元ファイルのフォルダに出力します）")
        self.dst_label.setWordWrap(True)
        row = QHBoxLayout()
        b1, b2 = QPushButton("参照（手動）"), QPushButton("自動")
        b1.clicked.connect(self.pick_dst)
        b2.clicked.connect(lambda: setattr(self, "manual_dst", None) or
                           self.dst_label.setText("自動（元ファイルのフォルダに出力します）"))
        row.addWidget(b1); row.addWidget(b2)
        gl.addWidget(self.dst_label); gl.addLayout(row)
        left.addWidget(g)
        self.manual_dst = None

        g = QGroupBox("変換オプション")
        gl = QVBoxLayout(g)
        row = QHBoxLayout()
        col = QVBoxLayout()
        self.mute = QCheckBox("音声なしモード")
        self.force30 = QCheckBox("強制30fps化")
        self.limit720 = QCheckBox("720p・512MB制限に収める（Xプレミアム未加入者向け）")
        col.addWidget(self.mute); col.addWidget(self.force30)
        col.addWidget(self.limit720)
        row.addLayout(col)
        col = QVBoxLayout()
        self.rot = {}
        for val, label in ((0, "回転しない"), (-90, "左に90度"),
                           (90, "右に90度"), (180, "180度")):
            rb = QRadioButton(label)
            rb.setChecked(val == 0)
            self.rot[val] = rb
            col.addWidget(rb)
        row.addLayout(col)
        gl.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("エンコーダ:"))
        self.enc_combo = QComboBox()
        for val, label in ENCODERS:
            self.enc_combo.addItem(label, val)
        self.enc_combo.setMaximumWidth(260)
        row.addWidget(self.enc_combo)
        row.addStretch(1)
        gl.addLayout(row)
        left.addWidget(g)

        # 詳細設定（標準画面には出さない）
        self.detail_btn = QPushButton("詳細設定 ▶")
        self.detail_btn.setCheckable(True)
        self.detail_btn.toggled.connect(self._toggle_detail)
        left.addWidget(self.detail_btn)
        self.detail_box = QGroupBox("詳細設定")
        dl = QVBoxLayout(self.detail_box)
        row = QHBoxLayout()
        row.addWidget(QLabel("画質値:"))
        self.quality = QSpinBox()
        self.quality.setRange(10, 40)
        self.quality.setValue(23)
        row.addWidget(self.quality)
        row.addStretch(1)
        dl.addLayout(row)
        guide = QLabel(
            "基準は23です。値を上げるとファイルは小さくなりますが画質は下がり、"
            "下げると画質は上がりますがファイルは大きくなります。"
            "目安: 18=高画質・大容量、23=標準、28=軽量。"
            "同じ数値でもエンコーダにより容量は変わります"
            "（NVENCはx264より大きくなりがちです）。"
            "「720p・512MB制限」ON時はビットレート制御になるため、この値は使いません。")
        guide.setWordWrap(True)
        dl.addWidget(guide)
        self.detail_box.setVisible(False)
        left.addWidget(self.detail_box)

        self.progress = QProgressBar()
        left.addWidget(self.progress)
        self.converting = False
        self.start_btn = QPushButton("変換開始")
        self.start_btn.clicked.connect(self._on_start_btn)
        left.addWidget(self.start_btn)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        left.addWidget(self.log)
        self.setCentralWidget(root)
        self.resize(480, 520)

    def _log(self, text):
        # 太字の検出結果以外は、ファイル名等をHTMLとして解釈させない
        self.log.append(html.escape(str(text)))

    # ---- ファイル選択 ----
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if urls:
            self.set_src(urls[0].toLocalFile())

    def pick_src(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "元ファイル", "",
            "動画 (*.mp4 *.mov *.mkv *.avi *.wmv *.webm *.m4v *.ts);;すべて (*)")
        if path:
            self.set_src(path)

    def set_src(self, path):
        self.src = Path(path)
        self.src_label.setText(str(self.src))
        # 手動出力先は前の動画用なので、新しい元ファイルでは自動に戻す
        self.manual_dst = None
        self.dst_label.setText("自動（元ファイルのフォルダに出力します）")

    def pick_dst(self):
        path, _ = QFileDialog.getSaveFileName(self, "出力ファイル", "", "MP4 (*.mp4)")
        if path:
            self.manual_dst = Path(path)
            self.dst_label.setText(str(self.manual_dst))


    def _toggle_detail(self, on):
        self.detail_box.setVisible(on)
        self.detail_btn.setText("詳細設定 ▼" if on else "詳細設定 ▶")

    def _on_start_btn(self):
        if self.converting:
            if self.thread:
                self.thread.cancel()
            return
        self.start()

    # ---- 変換 ----
    def start(self):
        if not self.src:
            QMessageBox.information(self, "未選択", "元ファイルを指定してください。")
            return
        if not self.ffmpeg:
            QMessageBox.warning(self, "ffmpegが見つかりません",
                                "ffmpeg.exe を配置してください。")
            return
        enc = self.enc_combo.currentData()
        if enc == "auto":
            self._log("エンコーダを検出中…")
            self.start_btn.setEnabled(False)
            self.detect_thread = DetectThread(self.ffmpeg)
            self.detect_thread.done.connect(self._detected)
            self.detect_thread.start()
            return
        self._log(f"{enc} を確認中…")
        self.start_btn.setEnabled(False)
        self.detect_thread = DetectThread(self.ffmpeg, enc)
        self.detect_thread.done.connect(self._detected)
        self.detect_thread.start()

    def _start_with(self, enc):
        rotate = next(v for v, rb in self.rot.items() if rb.isChecked())
        if self.manual_dst:
            dst = self.manual_dst
            try:
                same = dst.resolve() == self.src.resolve()
            except OSError:
                same = False
            if same:
                QMessageBox.warning(self, "出力先が元ファイルと同じです",
                    "出力先が元ファイルと同じため、元動画を上書きしてしまいます。"
                    "別の出力先を指定してください。")
                return
        else:
            dst = self.src.with_name(self.src.stem + "-Twitter.mp4")
            n = 1
            while dst.exists():
                dst = self.src.with_name(f"{self.src.stem}-Twitter({n}).mp4")
                n += 1

        duration = probe_duration(self.ffprobe, self.src) if self.ffprobe else 0
        if self.limit720.isChecked() and duration > 140:
            self._log("警告: 140秒（2分20秒）を超えています。"
                            "Xプレミアム未加入者は投稿できない場合があります。")
            QMessageBox.warning(self, "長さの警告",
                "140秒（2分20秒）を超えています。Xプレミアム未加入者は投稿できない"
                "場合がありますが、変換は続けます。")
        cmd = build_command(self.ffmpeg, self.src, dst, enc,
                            mute=self.mute.isChecked(),
                            force30=self.force30.isChecked(),
                            rotate=rotate,
                            quality=self.quality.value(),
                            limit720=self.limit720.isChecked())
        self.thread = ConvertThread(cmd, duration, dst=dst, src=self.src)
        self.thread.progress.connect(self.progress.setValue)
        self.thread.log.connect(self._log)
        self.thread.done.connect(self._finished)
        self.converting = True
        self.start_btn.setText("キャンセル")
        self.start_btn.setEnabled(True)
        self.progress.setValue(0)
        self.thread.start()

    def _detected(self, enc):
        if self.closing:
            return
        self.start_btn.setEnabled(True)
        if not enc:
            QMessageBox.warning(self, "利用不可",
                "選択したエンコーダはこのPCでは利用できません。自動または別のエンコーダを選んでください。")
            return
        self.log.append(f"<b>検出結果: {enc}</b>")
        self._start_with(enc)

    def closeEvent(self, e):
        self.closing = True
        # 変換中・検出中に閉じたら子プロセスを残さない
        t = getattr(self, "thread", None)
        if t is not None and t.isRunning():
            t.cancel()
            t.wait(5000)
        d = getattr(self, "detect_thread", None)
        if d is not None and d.isRunning():
            d.cancel()
            d.wait(5000)
        e.accept()

    def _finished(self, status, msg):
        self.converting = False
        self.start_btn.setText("変換開始")
        self.start_btn.setEnabled(True)
        self._log(msg)
        if status == "success":
            QMessageBox.information(self, "完了", "変換が完了しました。")
        elif status == "cancelled":
            pass  # エラーではないのでダイアログは出さない
        else:
            QMessageBox.critical(self, "エラー", msg[-800:])


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
