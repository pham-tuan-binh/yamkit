"""Watch the YAM in Rerun: every camera (color and depth), joint states and the
actions the robot executes, on the robot's clock. Never drives the robot."""
from __future__ import annotations

import asyncio
import contextlib

import rerun as rr
import rerun.blueprint as rrb
from livekit.portal import Observer, frame_bytes_to_numpy_rgb

from yamkit import token, url

CAMERAS = ("left_wrist", "top", "right_wrist")  # left to right, as the cameras sit
ARMS = ("left_arm", "right_arm")


def layout() -> rrb.Blueprint:
    """Color cameras on top, their depth beneath, then each arm's joints with
    the executed actions overlaid."""
    return rrb.Blueprint(
        rrb.Vertical(
            rrb.Horizontal(*(rrb.Spatial2DView(origin=f"camera/{c}", name=c) for c in CAMERAS)),
            rrb.Horizontal(*(rrb.Spatial2DView(origin=f"camera/{c}_depth", name=f"{c} depth") for c in CAMERAS)),
            rrb.Horizontal(*(rrb.TimeSeriesView(origin="/", contents=[f"state/{a}/**", f"action/{a}/**"], name=a)
                             for a in ARMS)),
            row_shares=[2, 2, 1.5],
        ),
        collapse_panels=True,
    )


def log_frame(name: str, frame) -> None:
    rr.set_time("robot_time", timestamp=frame.timestamp_us / 1e6)
    image = frame_bytes_to_numpy_rgb(frame.data, frame.width, frame.height)
    rr.log(f"camera/{name}", rr.Image(image).compress(jpeg_quality=80))


def log_values(kind: str, sample) -> None:
    """A State or an Action: one scalar plot per field."""
    rr.set_time("robot_time", timestamp=sample.timestamp_us / 1e6)
    for field, value in sample.values.items():
        rr.log(f"{kind}/{sample.group}/{field}", rr.Scalars(float(value)))


async def run() -> None:
    observer = Observer(action_subscription="active")
    await observer.connect(url(), token("yam-observer"))
    schema = (await observer.find_robot_participant(timeout=30)).get_schema()
    rr.init("yam", spawn=True)
    rr.send_blueprint(layout())

    for name in schema.videos:
        observer.on_video_frame(name, log_frame)
    observer.on_state(lambda state: log_values("state", state))
    observer.on_action(lambda action: log_values("action", action))
    print(f"[observer] watching {list(schema.videos)}; ctrl-c to stop", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await observer.disconnect()


def main() -> None:
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()
