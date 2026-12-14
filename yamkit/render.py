"""Render a recorded episode to a video of the web page: `yam-render recordings/<file>.rrd [--out file.mp4]`.

The video is the page itself, as it looked while the episode ran: the turns on the left (each plan, its cell and
what came back), the top camera large with the wrist cameras beside it, the joints beneath, and the task in the
bottom-left corner of the top camera. This script takes the episode out of the file `yam-recorder` wrote
(`web/public/replay/<name>/`: the turns, the joints and every camera frame), then `web/render.mjs` opens the page
on it in a headless browser, steps the robot's clock and saves each frame. `--speed 2` plays it twice as fast.

Needs the page's dependencies (`cd web && pnpm install && pnpm exec playwright install chromium`) and `ffmpeg`.
Never talks to a robot.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from rerun.chunk import RrdReader

from yamkit import ROOT

CAMERAS = ("top", "left_wrist", "right_wrist")
KEYPOINT = "keypoints/yam.episode"  # the agent's events: task, cell, result, notice, end
WEB = ROOT / "web"


def export(recording: Path, out: Path) -> dict:
    """The episode as the page replays it: episode.json and one JPEG per camera frame, times in seconds from the
    first top-camera frame."""
    frames: dict[str, list[tuple[int, bytes]]] = {c: [] for c in CAMERAS}
    joints: dict[str, list[tuple[int, float]]] = {}
    events: list[tuple[int, dict]] = []
    task = ""
    for chunk in RrdReader(str(recording)).stream().to_chunks():
        entity = str(chunk.entity_path).strip("/")
        batch = chunk.to_record_batch()
        if entity == "episode/task":
            task = batch.column("TextDocument:text")[0].as_py()[0]
        if "robot_time" not in batch.schema.names:
            continue
        times = [int(t) for t in batch.column("robot_time").cast("int64").to_numpy()]
        kind, _, name = entity.partition("/")
        if kind == "observation" and name in CAMERAS:
            blobs = batch.column("EncodedImage:blob")
            frames[name].extend((t, blobs[i].values.flatten().to_numpy().tobytes()) for i, t in enumerate(times))
        elif kind == "observation" and "Scalars:scalars" in batch.schema.names:
            values = batch.column("Scalars:scalars")
            joints.setdefault(name, []).extend((t, values[i].as_py()[0]) for i, t in enumerate(times))
        elif entity == KEYPOINT:
            payloads = batch.column("payload")
            events.extend((t, json.loads(payloads[i].as_py()[0])) for i, t in enumerate(times))
    if not frames["top"]:
        raise SystemExit(f"{recording} holds no frame of the top camera")
    for series in (*frames.values(), *joints.values(), events):
        series.sort(key=lambda item: item[0])
    start = frames["top"][0][0]
    seconds = lambda t: round((t - start) / 1e9, 4)  # noqa: E731

    shutil.rmtree(out, ignore_errors=True)
    episode = {"task": " ".join(task.split()), "duration": seconds(frames["top"][-1][0]), "frames": {}, "joints": {},
               "events": [{**event, "kind": event.pop("t"), "t": seconds(t)} for t, event in events]}
    for camera, shots in frames.items():
        (out / camera).mkdir(parents=True)
        episode["frames"][camera] = []
        for i, (t, jpeg) in enumerate(shots):
            (out / camera / f"{i:05d}.jpg").write_bytes(jpeg)
            episode["frames"][camera].append([seconds(t), f"{camera}/{i:05d}.jpg"])
    for side in ("left", "right"):  # one group per arm, its fields in the schema's order: the joints, then the gripper
        fields = sorted((f for f in joints if f.startswith(side + "_")), key=lambda f: ("gripper" in f, f))
        if not fields:
            continue
        rows = min(len(joints[f]) for f in fields)
        episode["joints"][f"{side}_arm"] = {
            "fields": fields,
            "t": [seconds(joints[fields[0]][i][0]) for i in range(rows)],
            "values": [[round(joints[f][i][1], 4) for f in fields] for i in range(rows)],
        }
    (out / "episode.json").write_text(json.dumps(episode))
    return episode


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("recording", type=Path, help="a .rrd file from yam-recorder")
    p.add_argument("--out", type=Path, help="the video to write (default: the recording's name with .mp4)")
    p.add_argument("--fps", type=int, default=15)
    p.add_argument("--speed", type=float, default=1.0, help="2 plays the episode twice as fast")
    p.add_argument("--workers", type=int, default=0, help="browser pages rendering at once (default: half the cores, at most 8)")
    p.add_argument("--size", default="1440x900", help="the page's size in pixels")
    p.add_argument("--keep", action="store_true", help="keep web/public/replay/<name>: the page opens it at ?replay=<name>")
    args = p.parse_args()
    name = args.recording.stem
    out = (args.out or args.recording.with_suffix(".mp4")).resolve()
    replay = WEB / "public" / "replay" / name
    episode = export(args.recording, replay)
    print(f"[render] {episode['duration']:.1f} s of episode, {len(episode['frames']['top'])} frames a camera, "
          f"{sum(e['kind'] == 'cell' for e in episode['events'])} cells")
    try:
        width, height = args.size.lower().split("x")
        subprocess.run(["node", "render.mjs", name, str(out), str(args.fps), str(args.speed), str(args.workers), width, height], cwd=WEB, check=True)
    finally:
        if not args.keep:
            shutil.rmtree(replay, ignore_errors=True)
    print(f"[render] wrote {out}")


if __name__ == "__main__":
    main()
