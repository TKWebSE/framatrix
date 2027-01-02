"""H.264 output settings, an offline NVENC smoke test and wall-clock measurements."""

import subprocess
from dataclasses import dataclass


@dataclass
class ExportStats:
    codec: str = "libx264"
    fallback: str = ""
    draw: float = 0
    pipe: float = 0
    finish: float = 0
    verify: float = 0
    seconds: float = 0
    size: int = 0

    def summary(self):
        mode = "GPU (NVENC)" if self.codec == "h264_nvenc" else "CPU (x264)"
        note = f"　{self.fallback}" if self.fallback else ""
        return f"{mode}　{self.seconds:.1f} 秒　{self.size / 1024**2:.2f} MiB{note}"

    def details(self):
        return (
            f"読込・合成 {self.draw:.2f} 秒　FFmpeg 転送・待機 {self.pipe:.2f} 秒　"
            f"圧縮・保存の完了待ち {self.finish:.2f} 秒　出力検査 {self.verify:.2f} 秒"
        )


class EncoderFailure(RuntimeError):
    """Retain diagnostics for classification, with the existing bounded UI message."""

    def __init__(self, detail):
        super().__init__("エンコード失敗 " + detail[-500:])
        self.detail = detail


def video_args(codec, crf, bitrate, preview=False):
    if codec == "h264_nvenc":
        rate = ["-b:v", f"{bitrate}k"] if bitrate else ["-cq", str(crf), "-b:v", "0"]
        options = ["-preset", "p4", "-rc", "vbr", *rate]
    else:
        rate = ["-b:v", f"{bitrate}k"] if bitrate else ["-crf", str(crf)]
        options = ["-preset", "ultrafast" if preview else "veryfast", "-threads", "3", *rate]
    return ["-c:v", codec, "-pix_fmt", "yuv420p", *options]


def nvenc_failed(detail):
    """Only retry failures attributable to the GPU, not an input or output error."""
    for line in detail.lower().splitlines():
        if any(name in line for name in ("nvenc", "cuda", "nvidia")) and any(
            clue in line
            for clue in (
                "memory",
                "driver",
                "cannot",
                "failed",
                "error",
                "invalid",
                "unsupported",
                "no capable",
            )
        ):
            return True
    return False


def nvenc_reason(detail):
    text = detail.lower()
    if "out of memory" in text or "out_of_memory" in text or "insufficient memory" in text:
        return "GPU メモリ不足"
    if "driver" in text or "nvenc api" in text:
        return "NVIDIA ドライバーが未対応"
    if "libcuda" in text or "nvcuda" in text or "no capable devices" in text:
        return "対応 GPU・ドライバーなし"
    return "NVENC で圧縮できませんでした"


def check_nvenc(process, encoders, w, h, fps, crf, bitrate, cancel):
    """Test the selected resolution and rate mode on three local synthetic frames."""
    if b" h264_nvenc " not in encoders:
        return "FFmpeg が NVENC に未対応です"
    args = [
        "-nostats",
        "-f",
        "lavfi",
        "-i",
        f"color=black:s={w}x{h}:r={fps}",
        "-frames:v",
        "3",
        *video_args("h264_nvenc", crf, bitrate),
        "-f",
        "null",
        "-",
    ]
    encoder = process(args, cancel)
    try:
        if encoder.proc.wait(timeout=10):
            return nvenc_reason(encoder.detail())
        return ""
    except subprocess.TimeoutExpired:
        return "NVENC の動作確認が時間切れになりました"
    finally:
        encoder.close()
