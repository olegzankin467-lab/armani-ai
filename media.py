"""Stable audio/video preprocessing for the separate media pipeline.

Text and vision tier routing stays in providers/qwen.py. This module only
turns a Telegram video into a small set of JPEG frames and, when present, a
mono WAV audio track. ffmpeg is supplied by the imageio-ffmpeg dependency.
"""

from __future__ import annotations

import io
import re
import subprocess
import tempfile
from pathlib import Path

MAX_VIDEO_BYTES = 50 * 1024 * 1024
MAX_VIDEO_SECONDS = 300
MAX_FRAMES = 4


class MediaError(Exception):
    """A media file cannot be processed safely."""


def _ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
    except ImportError as exc:  # pragma: no cover - deployment installs requirements
        raise MediaError("ffmpeg is not installed") from exc
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run_ffmpeg(args: list[str], timeout: int = 45) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [_ffmpeg_exe(), "-hide_banner", "-nostdin", *args],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaError("ffmpeg failed") from exc


def _video_duration(path: Path) -> float:
    # ffmpeg returns non-zero for `-i` without an output; Duration is still on stderr.
    result = _run_ffmpeg(["-i", str(path)], timeout=30)
    text = (result.stderr or b"").decode("utf-8", "ignore")
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not match:
        raise MediaError("video duration is unknown")
    hours, minutes, seconds = match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if duration <= 0 or duration > MAX_VIDEO_SECONDS:
        raise MediaError("video is too long or has no duration")
    return duration


def _frame_times(duration: float) -> list[float]:
    """Four evenly spaced timestamps, deduplicated for very short videos."""
    end = max(0.0, duration - 0.05)
    times = {0.0}
    for index in range(1, MAX_FRAMES):
        times.add(round(end * index / MAX_FRAMES, 3))
    return sorted(times)


def _shrink_frame(data: bytes) -> bytes:
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data)).convert("RGB")
        image.thumbnail((1280, 1280))
        output = io.BytesIO()
        image.save(output, "JPEG", quality=82, optimize=True)
        return output.getvalue()
    except Exception:
        return data


def _extract_audio(input_path: Path, output_path: Path) -> bytes | None:
    result = _run_ffmpeg([
        "-loglevel", "error", "-i", str(input_path), "-vn",
        "-ac", "1", "-ar", "16000", "-f", "wav", str(output_path),
    ])
    if result.returncode != 0 or not output_path.is_file():
        return None  # no audio stream, or an unsupported audio codec
    data = output_path.read_bytes()
    return data or None


def preprocess_video(data: bytes) -> tuple[list[bytes], bytes | None]:
    """Return (JPEG frames, optional WAV audio) for one Telegram video."""
    if not data:
        raise MediaError("empty video")
    if len(data) > MAX_VIDEO_BYTES:
        raise MediaError("video is too large")
    with tempfile.TemporaryDirectory(prefix="armani-video-") as directory:
        root = Path(directory)
        input_path = root / "input.video"
        input_path.write_bytes(data)
        duration = _video_duration(input_path)
        frames: list[bytes] = []
        for index, timestamp in enumerate(_frame_times(duration)):
            output_path = root / f"frame-{index}.jpg"
            result = _run_ffmpeg([
                "-loglevel", "error", "-ss", f"{timestamp:.3f}",
                "-i", str(input_path), "-frames:v", "1", "-q:v", "3",
                str(output_path),
            ])
            if result.returncode == 0 and output_path.is_file():
                frame = output_path.read_bytes()
                if frame:
                    frames.append(_shrink_frame(frame))
        if not frames:
            raise MediaError("no video frames")
        audio = _extract_audio(input_path, root / "audio.wav")
        return frames[:MAX_FRAMES], audio
