"""The agent's observer, in its own process: Portal's native library and the
agent's LiveKit SDK each bring a libwebrtc, and do not share a process well.

`python -m yamkit.agent.relay <identity> <room>` joins the agent's room as an
observer and writes one JSON line per joint sample to stdout, at most HZ a
group. It leaves when its stdin closes.
"""
from __future__ import annotations

import asyncio
import json
import signal
import sys
import time
from typing import Any

from livekit.portal import Observer

from yamkit import token, url

HZ = 15


async def run(identity: str, room: str) -> None:
    observer = Observer(action_subscription="active")
    await observer.connect(url(), token(identity, room))
    try:
        while True:
            try:
                robot = await observer.find_robot_participant(timeout=30)
                break
            except Exception:  # no robot yet: it may join later
                await asyncio.sleep(5)
        groups = {name: list(g.fields) for name, g in robot.get_schema().state.items()}
        last: dict[str, float] = {}

        def send(kind: str, sample: Any) -> None:
            key, now = f"{kind}/{sample.group}", time.monotonic()
            if now - last.get(key, 0.0) < 1 / HZ:
                return
            last[key] = now
            values = {k: float(v) for k, v in sample.values.items()}
            print(json.dumps({"kind": kind, "group": sample.group, "ts": sample.timestamp_us,
                              "values": values, "fields": groups.get(sample.group)}), flush=True)

        observer.set_raw_state(True)  # every group: no view reads them here
        observer.on_state(lambda s: send("state", s))
        observer.on_action(lambda a: send("action", a))
        await asyncio.to_thread(sys.stdin.read)  # until the agent closes it
    finally:
        await observer.disconnect()


def main() -> None:
    # The agent's job process ignores SIGTERM and SIGINT, and a child inherits that: restore them.
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    asyncio.run(run(sys.argv[1], sys.argv[2]))


if __name__ == "__main__":
    main()
