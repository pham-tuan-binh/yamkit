"""Render a recorded episode to a video: `yam-render recordings/<file>.rrd [--out file.mp4]`.

Reads a file `yam-recorder` wrote and draws it the way the page shows an episode: the task and the model's
current turn on the left, the top camera large with the two wrist cameras beside it, the result of the last
cell beneath, and the task in the bottom-left corner of the top camera. One video frame per `1/fps` s of the
robot's clock; `--speed 2` plays it twice as fast. Needs `ffmpeg` on the PATH. Never talks to a robot.
"""
from __future__ import annotations

import argparse
import bisect
import io
import re
import subprocess
import textwrap
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from rerun.chunk import RrdReader

CAMERAS = ("top", "left_wrist", "right_wrist")  # the first is the large one
W, H = 1440, 900
PAD = 16
LEFT_W = 444  # the turns' column
TOP_BOX = (LEFT_W + 2 * PAD, PAD, 640, 480)  # x, y, w, h
WRIST_W, WRIST_H = W - TOP_BOX[0] - TOP_BOX[2] - 2 * PAD, (480 - PAD) // 2
BG, PANEL, LINE, FG, MUTED, ACCENT = "#0b0d10", "#12151a", "#262b33", "#d4d9de", "#8a929c", "#5b9cf6"
FONTS = {
    "mono": ("DejaVuSansMono.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "Menlo.ttc", "Consolas.ttf"),
    "sans": ("DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "Helvetica.ttc", "Arial.ttf"),
}


def font(kind: str, size: int) -> ImageFont.ImageFont:
    for name in FONTS[kind]:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def read(path: Path) -> dict:
    """The episode: the task, each camera's (time, JPEG) frames, the replies and results as (time, text)."""
    episode = {"task": "", "frames": {c: [] for c in CAMERAS}, "reply": [], "result": []}
    for chunk in RrdReader(str(path)).stream().to_chunks():
        entity = str(chunk.entity_path).strip("/")
        batch = chunk.to_record_batch()
        names = batch.schema.names
        if entity == "episode/task":
            episode["task"] = batch.column("TextDocument:text")[0].as_py()[0]
        elif "robot_time" in names:
            times = batch.column("robot_time").cast("int64").to_numpy()
            if entity.startswith("observation/") and entity.split("/", 1)[1] in CAMERAS:
                blobs = batch.column("EncodedImage:blob")
                frames = episode["frames"][entity.split("/", 1)[1]]
                frames.extend((int(t), blobs[i].values.flatten().to_numpy().tobytes()) for i, t in enumerate(times))
            elif entity in ("turn/reply", "turn/result"):
                texts = batch.column("TextDocument:text")
                episode[entity.split("/")[1]].extend((int(t), texts[i].as_py()[0]) for i, t in enumerate(times))
    for series in (*episode["frames"].values(), episode["reply"], episode["result"]):
        series.sort(key=lambda item: item[0])
    if not episode["frames"][CAMERAS[0]]:
        raise SystemExit(f"{path} holds no frame of the {CAMERAS[0]} camera")
    return episode


def latest(series: list, t: int):
    """The last item of a (time, value) series at or before t; the first one before any."""
    i = bisect.bisect_right(series, t, key=lambda item: item[0])
    return series[max(i - 1, 0)][1] if series else None


def plain(markdown: str) -> tuple[str, str]:
    """A turn's text as (heading, body), without its Markdown marks."""
    if markdown.strip() == "*running*":  # what the recorder shows while a cell runs
        return "Result", "the cell is running"
    heading, _, body = markdown.partition("\n")
    body = re.sub(r"^```\w*\n?|```$", "", body.strip(), flags=re.MULTILINE)
    return heading.lstrip("# ").strip(), body.strip()


def wrap(text: str, width: int) -> list[str]:
    lines = []
    for line in text.split("\n"):
        lines.extend(textwrap.wrap(line, width, subsequent_indent="  ", replace_whitespace=False) or [""])
    return lines


def panel(size: tuple[int, int], label: str, text: str, mono: ImageFont.ImageFont, small: ImageFont.ImageFont) -> Image.Image:
    """A boxed text panel: a small label, then as many lines of the text as fit (the end of it when it is long)."""
    w, h = size
    image = Image.new("RGB", size, PANEL)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, w - 1, h - 1), outline=LINE)
    draw.text((12, 10), label.upper(), font=small, fill=ACCENT)
    step = mono.size + 5
    chars = max(int((w - 24) / (mono.getlength("abcdefghij") / 10)), 20)
    lines = wrap(text, chars)
    room = (h - 44) // step
    if len(lines) > room:
        lines = [*lines[: room - 1], f"… {len(lines) - room + 1} more lines"]
    for i, line in enumerate(lines):
        draw.text((12, 36 + i * step), line, font=mono, fill=FG)
    return image


def camera(jpeg: bytes | None, size: tuple[int, int], label: str, small: ImageFont.ImageFont) -> Image.Image:
    image = Image.open(io.BytesIO(jpeg)).convert("RGB").resize(size) if jpeg else Image.new("RGB", size, PANEL)
    draw = ImageDraw.Draw(image)
    box = draw.textbbox((0, 0), label, font=small)
    draw.rectangle((8, 8, 8 + box[2] + 12, 8 + box[3] + 10), fill=BG)
    draw.text((14, 12), label, font=small, fill=MUTED)
    return image


def render(path: Path, out: Path, fps: int, speed: float) -> None:
    episode = read(path)
    mono, small, title = font("mono", 13), font("mono", 11), font("sans", 17)
    top = episode["frames"][CAMERAS[0]]
    start, end = top[0][0], top[-1][0]
    count = max(int((end - start) / 1e9 * fps / speed), 1)
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
         "-i", "-", "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)],
        stdin=subprocess.PIPE,
    )
    task = " ".join(episode["task"].split())
    task_panel = panel((LEFT_W, 92), "task", task, font("sans", 14), small)
    x0, y0, tw, th = TOP_BOX
    below = (W - x0 - PAD, H - y0 - th - 2 * PAD)
    cached: dict = {}
    for n in range(count):
        t = start + int(n / fps * speed * 1e9)
        reply, result = latest(episode["reply"], t), latest(episode["result"], t)
        if (reply, result) != cached.get("key"):  # the text panels change only between turns
            heading, body = plain(reply) if reply and episode["reply"][0][0] <= t else ("Turn", "waiting for the model")
            r_heading, r_body = plain(result) if result and episode["result"][0][0] <= t else ("Result", "")
            cached = {"key": (reply, result),
                      "turn": panel((LEFT_W, H - 92 - 3 * PAD), heading, body, mono, small),
                      "result": panel(below, r_heading, r_body, mono, small)}
        frame = Image.new("RGB", (W, H), BG)
        frame.paste(task_panel, (PAD, PAD))
        frame.paste(cached["turn"], (PAD, 92 + 2 * PAD))
        frame.paste(camera(latest(top, t), (tw, th), "TOP", small), (x0, y0))
        for i, name in enumerate(CAMERAS[1:]):
            shot = camera(latest(episode["frames"][name], t), (WRIST_W, WRIST_H), name.replace("_", " ").upper(), small)
            frame.paste(shot, (x0 + tw + PAD, y0 + i * (WRIST_H + PAD)))
        frame.paste(cached["result"], (x0, y0 + th + PAD))
        draw = ImageDraw.Draw(frame)
        label = f"TASK  {task}"  # in the bottom-left corner of the top camera
        while title.getlength(label) > tw - 40 and len(label) > 12:
            label = label[:-2].rstrip() + "…"
        box = draw.textbbox((0, 0), label, font=title)
        draw.rectangle((x0 + 8, y0 + th - box[3] - 26, x0 + 8 + box[2] + 20, y0 + th - 8), fill=BG)
        draw.text((x0 + 18, y0 + th - box[3] - 18), label, font=title, fill="#ffffff")
        clock = f"{(t - start) / 1e9:5.1f} s"
        draw.text((W - PAD - small.getlength(clock), H - PAD - 10), clock, font=small, fill=MUTED)
        ffmpeg.stdin.write(np.asarray(frame).tobytes())
    ffmpeg.stdin.close()
    if ffmpeg.wait():
        raise SystemExit("ffmpeg failed")
    print(f"[render] wrote {out}: {count} frames, {count / fps:.1f} s of video for {(end - start) / 1e9:.1f} s of episode")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("recording", type=Path, help="a .rrd file from yam-recorder")
    p.add_argument("--out", type=Path, help="the video to write (default: the recording's name with .mp4)")
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--speed", type=float, default=1.0, help="2 plays the episode twice as fast")
    args = p.parse_args()
    render(args.recording, args.out or args.recording.with_suffix(".mp4"), args.fps, args.speed)


if __name__ == "__main__":
    main()
