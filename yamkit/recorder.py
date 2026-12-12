"""Record episodes to Rerun files: `yam-recorder [--out recordings]`.

Joins the room as an observer and writes one `.rrd` per episode, on the robot's
clock: the three cameras, each arm's joints measured and commanded, and the
agent's turns (the task, each reply with its cell, each result). `rerun <file>`
opens it laid out as the page: the turns on the left, one camera large and two
beside it, the joints beneath. The robot, simulated or real, is recorded the
same way. Never drives the robot.

An episode starts when the agent gets a task and ends 2 s after the agent says
it ended; a new task, or ctrl-c, ends one still open. Nothing is written
between episodes. The rest of the file is Portal's own recording
(`livekit.portal.recording.RrdSink`): `observation/<field or camera>`,
`action/<sender>/<field>`, `keypoints/<type>`, `portal/schema`.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
from pathlib import Path

import rerun as rr
import rerun.blueprint as rrb
from livekit.portal import Keypoint, Observer
from livekit.portal.recording import RrdSink, SessionInfo

from yamkit import ROOT, token, url

KEYPOINT = "yam.episode"  # what the agent sends (agent/main.py `Session.mark`): {"t": task | cell | result | notice | end}
CAMERAS = ("top", "left_wrist", "right_wrist")  # the first is the large one
COLORS = (0x5B9CF6FF, 0xE8964EFF, 0xB48CF2FF, 0x46B97AFF, 0xD6A13DFF, 0xE0605AFF, 0xD4D9DEFF)  # the page's plot palette, RGBA
MARKDOWN = rr.MediaType.MARKDOWN
END_AFTER_S = 2  # the last frames after the agent says the episode ended


def layout(arms: dict[str, list[str]]) -> rrb.Blueprint:
    """The page: the turns in a column on the left; on the right one camera large
    with two beside it, and each arm's joints beneath. `arms` are the state groups' fields."""
    large, *small = (rrb.Spatial2DView(origin=f"observation/{c}", name=c.replace("_", " ")) for c in CAMERAS)
    turns = rrb.Vertical(
        rrb.TextDocumentView(origin="episode/task", name="task"),
        rrb.TextDocumentView(origin="turn/reply", name="turn"),
        rrb.TextDocumentView(origin="turn/result", name="result"),
        rrb.TextLogView(origin="episode/log", name="episode"),
        row_shares=[1, 4, 3, 1],
    )
    plots = (rrb.TimeSeriesView(origin="/", name=group.replace("_", " "),
                                contents=[f"{kind}/{f}" for f in fields for kind in ("observation", "commanded")])
             for group, fields in arms.items())
    stage = rrb.Vertical(
        rrb.Horizontal(large, rrb.Vertical(*small), column_shares=[2, 1]),
        rrb.Horizontal(*plots),
        row_shares=[3, 2],
    )
    return rrb.Blueprint(rrb.Horizontal(turns, stage, column_shares=[1, 2]), collapse_panels=True)


def fenced(text: str, language: str = "") -> str:
    return f"```{language}\n{text.rstrip()}\n```"


class EpisodeSink(RrdSink):
    """Portal's recording, plus what makes it the page: the agent's turns as text,
    the commanded joints beside the measured ones, the layout; without the depth tracks."""

    def __init__(self, directory: Path, task: str, jpeg_quality: int = 85) -> None:
        super().__init__(directory, jpeg_quality)
        self.task = task

    def open(self, session: SessionInfo) -> None:
        super().open(session)
        rec = self._rec
        arms = {name: list(group.fields) for name, group in session.schema.state.items()}
        rec.send_blueprint(layout(arms))
        rec.log("episode/task", rr.TextDocument(self.task), static=True)
        for fields in arms.values():  # a joint keeps its colour in both arms; commanded is the thin line
            for field, color in zip(fields, COLORS):
                name = field.split("_", 1)[1]
                rec.log(f"observation/{field}", rr.SeriesLines(colors=color, names=name, widths=1.5), static=True)
                rec.log(f"commanded/{field}", rr.SeriesLines(colors=color, names=f"{name} commanded", widths=0.5),
                        static=True)

    def write_frame(self, track: str, frame) -> None:
        if track in CAMERAS:
            super().write_frame(track, frame)

    def write_action(self, action) -> None:
        super().write_action(action)
        rec = self._at(action.timestamp_us)
        for name, value in action.values.items():
            rec.log(f"commanded/{name}", rr.Scalars(float(value)))

    def write_keypoint(self, keypoint: Keypoint) -> None:
        super().write_keypoint(keypoint)
        if keypoint.type != KEYPOINT:
            return
        rec, event = self._at(keypoint.timestamp_us), keypoint.payload
        kind = event.get("t")
        if kind == "cell":  # the reply holds its cell: shown whole, as the model wrote it
            rec.log("turn/reply", rr.TextDocument(f"### Turn {event['n']}\n\n{event['reply']}", media_type=MARKDOWN))
            rec.log("turn/result", rr.TextDocument("*running*", media_type=MARKDOWN))
            rec.log("episode/log", rr.TextLog(f"turn {event['n']}: cell started"))
        elif kind == "result":
            title = "First observation" if event["n"] == 0 else f"Result of cell {event['n']}"
            rec.log("turn/result", rr.TextDocument(f"### {title}\n\n{fenced(event['text'])}", media_type=MARKDOWN))
            ended = "" if event.get("done") is None else f", done({event['done']!r})"
            rec.log("episode/log", rr.TextLog(f"turn {event['n']}: {event['status']}{ended}"))
        elif kind in ("notice", "end"):
            rec.log("episode/log", rr.TextLog(event.get("text") or "episode ended"))


async def run(out: Path) -> None:
    observer = Observer(action_subscription="active")
    await observer.connect(url(), token("yam-recorder"))
    while True:
        try:
            await observer.find_robot_participant(timeout=30)
            break
        except Exception:  # no robot yet: it may join later
            await asyncio.sleep(5)
    sink: EpisodeSink | None = None
    ending: asyncio.Task | None = None
    closing = asyncio.Lock()  # a new episode opens only once the last one's file is closed

    async def close() -> None:
        nonlocal sink
        async with closing:
            if sink is None:
                return
            await asyncio.to_thread(observer.stop_recording)
            print(f"[recorder] wrote {sink.path}", flush=True)
            sink = None

    async def close_later() -> None:
        await asyncio.sleep(END_AFTER_S)
        await asyncio.shield(close())

    async def on_keypoint(keypoint: Keypoint) -> None:
        nonlocal sink, ending
        if keypoint.type != KEYPOINT:
            return
        kind = keypoint.payload.get("t")
        if kind == "task":
            if ending is not None:
                ending.cancel()
            await close()  # an episode still open ends here
            sink = EpisodeSink(out, keypoint.payload["text"])
            observer.record_to(sink, metrics_interval_s=None)
            print(f"[recorder] recording: {keypoint.payload['text'][:80]!r}", flush=True)
        elif kind == "end" and sink is not None:
            ending = asyncio.ensure_future(close_later())

    observer.on_keypoint(on_keypoint)
    print(f"[recorder] waiting for episodes; files go to {out}; ctrl-c to stop", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await close()
        await observer.disconnect()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, default=ROOT / "recordings", help="where the .rrd files go")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run(p.parse_args().out))


if __name__ == "__main__":
    main()
