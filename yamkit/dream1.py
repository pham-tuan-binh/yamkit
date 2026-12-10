"""dream-1: a Portal operator that runs Dream Labs' Dream-1 model on the YAM.

RPC `run_prompt {prompt, duration_s?}`: dream-1 makes itself the active
operator and runs the task until `duration_s` (default 60) passes, another
operator takes control, or another `run_prompt` replaces it. It returns at
once; the task runs in the background. Needs DREAM_API_KEY (.env.local or
~/.dreamlabs/credentials).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import io
from typing import Annotated

import dream
from livekit.portal import Observation, Operator
from PIL import Image

from yamkit import token, url

IDENTITY = "dream-1"
CHECKPOINT = "dreamlabs/dream-1-beta"
FRAME_SIZE = (320, 176)  # what Dream-1 reads: center-cropped from 640x480
CAMERAS = {"video.overhead": "top", "video.wrist_l": "left_wrist", "video.wrist_r": "right_wrist"}
SIDES = {"q_l_chunk": "left", "q_r_chunk": "right"}  # chunk key -> arm
FIELDS = {side: [*(f"{side}_joint_{i}" for i in range(1, 7)), f"{side}_gripper"] for side in SIDES.values()}
VIEW = {"name": "dream", "rate": 5, "include": ["left_arm", "right_arm", *CAMERAS.values()]}  # Dream-1 reads 5 Hz

META = {"description": "Dream Labs' Dream-1 policy, driving both YAM arms from a task prompt."}


def jpeg(frame) -> str:
    """A Portal frame as the base64 JPEG Dream-1 reads: center-cropped to its aspect, then resized."""
    image = Image.frombytes("RGB", (frame.width, frame.height), bytes(frame.data))
    height = frame.width * FRAME_SIZE[1] // FRAME_SIZE[0]
    top = (frame.height - height) // 2
    image = image.crop((0, top, frame.width, top + height)).resize(FRAME_SIZE)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=85)
    return base64.b64encode(buffer.getvalue()).decode()


class Dream1:
    def __init__(self, operator: Operator) -> None:
        self.operator = operator
        self.client = dream.DreamClient()
        self.prompt: str | None = None
        self.observed = False  # the episode has an observation to send
        self.task: asyncio.Task | None = None

    def on_observation(self, obs: Observation) -> None:
        """Every observation of the 5 Hz view goes into Dream-1's frame window while a task runs."""
        if self.prompt is None or any(camera not in obs.frames for camera in CAMERAS.values()):
            return
        frames = {key: jpeg(obs.frames[camera]) for key, camera in CAMERAS.items()}
        state = obs.state
        values = {"prompt": self.prompt}
        for side, (*arm, gripper) in FIELDS.items():
            values[f"state.{side}_arm"] = [state[f] for f in arm]
            values[f"state.{side}_gripper"] = [state[gripper]]
        self.client.set_observation(frames, values, timestamp=obs.timestamp_us / 1e6)
        self.observed = True

    async def run_prompt(
        self,
        prompt: Annotated[str, "the task, e.g. 'put the cup on the plate'"],
        duration_s: Annotated[float, "how long to run it, in seconds"] = 60.0,
    ) -> str:
        """Take control of the robot and run Dream-1 on this task. Returns at once; the task runs
        until duration_s passes, another operator takes control, or another run_prompt replaces it."""
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.operator.set_active_operator(self.operator.identity)
        self.task = asyncio.create_task(self.run(prompt, duration_s))
        return f"running '{prompt}' for {duration_s:g} s"

    async def get_action(self, commanded: dict | None) -> dict:
        """One chunk, waiting out a model that is still starting (pool_warming) or busy."""
        while True:
            try:
                return await asyncio.to_thread(self.client.get_action, commanded=commanded)
            except dream.DreamServerError as e:
                if not e.retryable:
                    raise
                print(f"[dream-1] {e.reason}; retrying in {e.retry_after_s or 1:g} s", flush=True)
                await asyncio.sleep(e.retry_after_s or 1)

    async def run(self, prompt: str, duration_s: float) -> None:
        """Play each chunk's rows at the policy's rate, refilling as the client's pacing says."""
        self.client.reset_episode()
        self.prompt, self.observed = prompt, False
        loop = asyncio.get_running_loop()
        end = loop.time() + duration_s
        chunk, row, played, took_over = None, 0, 0, 0  # chunk, its next row, rows played, `played` when it took over
        request, requested_at, commanded = None, 0, None
        print(f"[dream-1] running '{prompt}' for {duration_s:g} s", flush=True)
        try:
            while loop.time() < end and self.operator.get_active_operator() == self.operator.identity:
                if request is None and self.observed and (chunk is None or self.client.refill_due(
                        played - took_over, len(chunk["q_l_chunk"]) - row)):
                    request, requested_at = asyncio.create_task(self.get_action(commanded)), played
                if request is not None and request.done():
                    # A chunk takes over at the row the loop has reached during its round trip.
                    chunk, row, took_over, request = request.result(), played - requested_at, played, None
                if chunk is not None:
                    i = min(row, len(chunk["q_l_chunk"]) - 1)  # past the end: hold its last row
                    commanded = {key: list(chunk[key][i]) for key in SIDES}
                    self.operator.send_action({
                        f: v for key, side in SIDES.items() for f, v in zip(FIELDS[side], commanded[key])
                    })
                    row, played = row + 1, played + 1
                await asyncio.sleep(1 / self.client.action_hz)
        except Exception as e:  # a background task: say why it stopped
            print(f"[dream-1] task failed: {e!r}", flush=True)
        finally:
            self.prompt = None
            if request is not None:
                request.cancel()
            print(f"[dream-1] done: '{prompt}'", flush=True)


async def run() -> None:
    operator = Operator(meta=META)
    dream1 = Dream1(operator)
    operator.rpc(dream1.run_prompt)
    await operator.connect(url(), token(IDENTITY))
    await operator.find_robot_participant(timeout=30)
    operator.add_view(**VIEW)
    operator.on_observation(dream1.on_observation, view=VIEW["name"])
    # ik: dream-1-beta also reads each hand's pose (state.<side>_eef_xyz, _eef_rot6, _grip); the client
    # computes them from the joints by the YAM's forward kinematics. Head `joint` plays the model's joints.
    dream1.client.policy({"checkpoint": CHECKPOINT, "robot": "yam", "ik": {"arm": "yam", "head": "joint"}})
    print(f"[dream-1] ready as '{IDENTITY}'; waiting for run_prompt", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await operator.disconnect()
        dream1.client.close()


def main() -> None:
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()
