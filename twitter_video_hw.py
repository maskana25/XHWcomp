# -*- coding: utf-8 -*-
"""X用HW動画圧縮
Intel QSV / AMD AMF(VCN) / NVIDIA NVENC / libx264 対応。
ffmpeg.exe / ffprobe.exe を同フォルダかPATHに置いてください。
"""
import os, re, shutil, subprocess, sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QRadioButton, QTextEdit, QVBoxLayout, QWidget,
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


def encoder_works(ffmpeg, enc):
    """短いテストエンコードで実際に使えるか判定する。"""
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
           "-f", "lavfi", "-i", "color=black:s=320x240:r=30:d=0.2",
           "-frames:v", "5", "-c:v", enc, "-f", "null", "-"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW)
        try:
            return proc.wait(timeout=10) == 0
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return False
    except Exception:
        return False


def detect_encoder(ffmpeg):
    for enc in ("h264_nvenc", "h264_qsv", "h264_amf"):
        if encoder_works(ffmpeg, enc):
            return enc
    return "libx264"


def build_command(ffmpeg, src, dst, encoder, mute=False, force30=False,
                  rotate=0):
    vf = []
    if rotate == 90:
        vf.append("transpose=1")
    elif rotate == -90:
        vf.append("transpose=2")
    elif rotate == 180:
        vf.append("hflip,vflip")
    vf.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    if force30:
        vf.append("fps=30")
    vf.append("format=yuv420p")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", str(src),
           "-vf", ",".join(vf)]

    if encoder == "h264_nvenc":
        cmd += ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "23",
                "-profile:v", "high"]
    elif encoder == "h264_qsv":
        cmd += ["-c:v", "h264_qsv", "-preset", "medium",
                "-global_quality", "23", "-profile:v", "high"]
    elif encoder == "h264_amf":
        cmd += ["-c:v", "h264_amf", "-quality", "quality",
                "-qp_i", "23", "-qp_p", "23", "-profile:v", "high"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "23",
                "-profile:v", "high"]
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

    def run(self):
        if self.enc:
            self.done.emit(self.enc if encoder_works(self.ffmpeg, self.enc) else "")
        else:
            self.done.emit(detect_encoder(self.ffmpeg))


class ConvertThread(QThread):
    progress = Signal(int)
    log = Signal(str)
    done = Signal(bool, str)

    def __init__(self, cmd, duration):
        super().__init__()
        self.cmd, self.duration, self.proc = cmd, duration, None

    def run(self):
        self.log.emit(" ".join(f'"{c}"' if " " in c else c for c in self.cmd))
        self.proc = subprocess.Popen(
            self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW)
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
        if rc == 0:
            self.progress.emit(100)
            self.done.emit(True, "変換完了")
        else:
            self.done.emit(False, "\n".join(tail[-15:]) or f"ffmpeg終了コード {rc}")

    def cancel(self):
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
        self._build_ui()
        if not self.ffmpeg:
            QMessageBox.warning(self, "ffmpegが見つかりません",
                "ffmpeg.exe をこのアプリと同じフォルダに置くか、PATHを通してください。")

    def _build_ui(self):
        root = QWidget()
        layout = QHBoxLayout(root)
        left = QVBoxLayout()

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
        col.addWidget(self.mute); col.addWidget(self.force30)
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
        row.addWidget(self.enc_combo)
        gl.addLayout(row)
        left.addWidget(g)

        self.progress = QProgressBar()
        left.addWidget(self.progress)
        row = QHBoxLayout()
        self.start_btn = QPushButton("変換開始")
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton("キャンセル")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(lambda: self.thread and self.thread.cancel())
        row.addWidget(self.start_btn); row.addWidget(self.cancel_btn)
        left.addLayout(row)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        left.addWidget(self.log)
        layout.addLayout(left, 3)

        self.preview = QLabel("元ファイルを指定してください")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumWidth(180)
        layout.addWidget(self.preview, 1)
        self.setCentralWidget(root)
        self.resize(680, 560)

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
        self._thumbnail()

    def pick_dst(self):
        path, _ = QFileDialog.getSaveFileName(self, "出力ファイル", "", "MP4 (*.mp4)")
        if path:
            self.manual_dst = Path(path)
            self.dst_label.setText(str(self.manual_dst))

    def _thumbnail(self):
        if not self.ffmpeg or not self.src:
            return
        tmp = Path(os.environ.get("TEMP", "/tmp")) / "twitter_hw_thumb.png"
        try:
            subprocess.run([self.ffmpeg, "-hide_banner", "-nostdin",
                            "-loglevel", "error", "-y", "-ss", "1",
                            "-i", str(self.src), "-frames:v", "1",
                            "-vf", "scale=180:-1", str(tmp)],
                           capture_output=True, timeout=15,
                           stdin=subprocess.DEVNULL,
                           creationflags=CREATE_NO_WINDOW)
        except Exception:
            return
        if tmp.exists():
            self.preview.setPixmap(QPixmap(str(tmp)))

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
            self.log.append("エンコーダを検出中…")
            self.start_btn.setEnabled(False)
            self.detect_thread = DetectThread(self.ffmpeg)
            self.detect_thread.done.connect(self._detected)
            self.detect_thread.start()
            return
        self.log.append(f"{enc} を確認中…")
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

        cmd = build_command(self.ffmpeg, self.src, dst, enc,
                            mute=self.mute.isChecked(),
                            force30=self.force30.isChecked(),
                            rotate=rotate)
        duration = probe_duration(self.ffprobe, self.src) if self.ffprobe else 0
        self.thread = ConvertThread(cmd, duration)
        self.thread.progress.connect(self.progress.setValue)
        self.thread.log.connect(self.log.append)
        self.thread.done.connect(self._finished)
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress.setValue(0)
        self.thread.start()

    def _detected(self, enc):
        self.start_btn.setEnabled(True)
        if not enc:
            QMessageBox.warning(self, "利用不可",
                "選択したエンコーダはこのPCでは利用できません。自動または別のエンコーダを選んでください。")
            return
        self.log.append(f"検出結果: {enc}")
        self._start_with(enc)

    def closeEvent(self, e):
        # 変換中・検出中に閉じたら子プロセスを残さない
        t = getattr(self, "thread", None)
        if t is not None and t.isRunning():
            t.cancel()
            t.wait(5000)
        d = getattr(self, "detect_thread", None)
        if d is not None and d.isRunning():
            d.wait(11000)
        e.accept()

    def _finished(self, ok, msg):
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.log.append(msg)
        if ok:
            QMessageBox.information(self, "完了", "変換が完了しました。")
        else:
            QMessageBox.critical(self, "エラー", msg[-800:])


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
