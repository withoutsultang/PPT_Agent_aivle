import json
from pathlib import Path
import subprocess

import pytest
from PIL import Image

import agent_nodes as nodes
import chapters
from utils import render_mp4


def synthetic_slide(directory, index, color, seconds, speed):
    image = directory / f"{index}.png"
    audio = directory / f"{index}.wav"
    path = directory / f"slide-{index:03d}.mp4"
    Image.new("RGB", (96, 64), color).save(image)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={seconds}", "-af", nodes.atempo_filter(speed),
                    str(audio)], check=True)
    render_mp4(str(image), str(audio), str(path), 96, 64)
    return str(path)


def merge(directory, paths):
    return nodes.node_concat({"work_dir": str(directory), "video_paths": paths, "total_slides": len(paths)})


def test_real_speed_adjusted_chapters(tmp_path):
    paths = [synthetic_slide(tmp_path, i, color, seconds, 1.5)
             for i, (color, seconds) in enumerate([("black", 0.72), ("white", 1.2), ("gray", 0.96)], 1)]
    result = merge(tmp_path, paths)
    data = json.loads((tmp_path / "chapters.json").read_text())
    final = result["final_video"]
    # Independent oracle: classify each actual decoded frame by brightness and
    # take its display timestamp from ffprobe (not the scene detector).
    pixels = subprocess.check_output(["ffmpeg", "-v", "error", "-i", final, "-map", "0:v:0",
        "-vf", "scale=1:1,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
    frames = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_frames", "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", final]))["frames"]
    assert len(pixels) == len(frames)
    colors = [0 if p < 60 else 2 if p < 190 else 1 for p in pixels]
    changes = [i for i in range(1, len(colors)) if colors[i] != colors[i-1]]
    assert [colors[0], *[colors[i] for i in changes]] == [0, 1, 2]
    starts = [0, *[round(float(frames[i]["best_effort_timestamp_time"]) * 1000) for i in changes]]
    assert [item["start_ms"] for item in data["chapters"]] == starts
    assert [item["end_ms"] for item in data["chapters"]] == starts[1:] + [data["duration_ms"]]
    assert 1750 < data["duration_ms"] < 2100


def test_missing_or_reordered(tmp_path):
    path = tmp_path / "slide-002.mp4"
    path.touch()
    for paths in ([], [path], [tmp_path / "slide-001.mp4"]):
        with pytest.raises(ValueError):
            chapters.chapter_data(paths, tmp_path / "final.mp4")


def test_probe_failure_keeps_video(tmp_path, monkeypatch):
    clip = synthetic_slide(tmp_path, 1, "white", 0.4, 1)
    def fail(_):
        raise subprocess.TimeoutExpired("ffprobe", 30)
    monkeypatch.setattr(chapters, "ffprobe_duration", fail)
    result = merge(tmp_path, [clip])
    assert Path(result["final_video"]).stat().st_size > 0
    assert not (tmp_path / "chapters.json").exists()
    assert "실패" in result["notices"][-1]


def test_one_slide_and_ambiguous_cut(tmp_path):
    clip = synthetic_slide(tmp_path, 1, "white", 0.4, 1)
    merge(tmp_path, [clip])
    file = tmp_path / "chapters.json"
    assert json.loads(file.read_text())["chapters"][0]["start_ms"] == 0
    other = tmp_path / "second"
    other.mkdir()
    duplicate = synthetic_slide(other, 2, "white", 0.6, 1)
    result = merge(other, [clip, duplicate])
    assert Path(result["final_video"]).exists()
    assert not (other / "chapters.json").exists()


def test_duration_mismatch(tmp_path, monkeypatch):
    clip = tmp_path / "slide-001.mp4"
    clip.touch()
    monkeypatch.setattr(chapters, "ffprobe_duration", lambda path: 0.4 if path == str(clip) else 0.8)
    with pytest.raises(ValueError, match="길이"):
        chapters.chapter_data([clip], tmp_path / "final.mp4")
