"""Locate cuts in the delivered video and cross-check them against the ordered still-slide clips."""
import json
import math
from pathlib import Path
import re
import subprocess

from utils import ffprobe_duration


def chapter_data(paths, final):
    if not paths:
        raise ValueError("슬라이드 영상이 없습니다.")
    expected = []
    elapsed = 0.0
    for slide, path in enumerate(map(Path, paths), 1):
        if path.name != f"slide-{slide:03d}.mp4" or not path.is_file():
            raise ValueError("슬라이드 순서 또는 파일을 확인할 수 없습니다.")
        expected.append(round(elapsed * 1000))
        elapsed += ffprobe_duration(str(path))

    duration = ffprobe_duration(str(final))
    # The renderer uses 25 fps. Allow one frame plus one 48 kHz AAC packet
    # for muxing padding. Boundaries below are measured, never snapped to this estimate.
    tolerance_ms = 62
    end_ms = round(duration * 1000)
    if abs(duration - elapsed) * 1000 > tolerance_ms:
        raise ValueError("병합 길이가 슬라이드 길이 합계와 일치하지 않습니다.")

    # Only the final encode contains the delivered picture timestamps. The pipeline
    # renders one still per slide. Ambiguous (e.g. identical) transitions are omitted.
    result = subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-i", str(final), "-map", "0:v:0",
        "-vf", "settb=1/1000,select='gt(scene,0.02)',metadata=print:file=-",
        "-an", "-f", "null", "-",
    ], check=True, capture_output=True, text=True, timeout=max(60, math.ceil(duration * 2)))
    starts = [0] + [int(value) for value in re.findall(r"^frame:\s*\d+\s+pts:\s*(-?\d+)\s", result.stdout, re.M)]
    if (len(starts) != len(expected)
            or any(abs(actual - nominal) > tolerance_ms for actual, nominal in zip(starts, expected))
            or any(b <= a for a, b in zip(starts, starts[1:] + [end_ms]))):
        raise ValueError("완성 영상의 전환 지점을 확인할 수 없습니다.")
    return {"duration_ms": end_ms, "chapters": [
        {"slide": i, "start_ms": start, "end_ms": end}
        for i, (start, end) in enumerate(zip(starts, starts[1:] + [end_ms]), 1)
    ]}
