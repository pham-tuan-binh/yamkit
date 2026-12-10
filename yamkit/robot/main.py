"""Expose a simulated bimanual YAM (abc-sim) over a LiveKit Portal session.

The sim always runs one task: a new episode starts once it succeeds, or on
reset_environment. Each tick: step the physics, send state and every camera (color and
depth), and command the arms from the active operator's latest action.
"""
from __future__ import annotations

import asyncio
import contextlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Literal

from livekit.portal import Robot, RpcError, RpcInvocationData

from yamkit import token, url

from .sim import Refused, SimYam, Unreachable

SCHEMA = Path(__file__).with_name("robot.yaml")
TASK = "put_plastic_bottles_in_bin"
SUCCESS_HOLD_S = 3  # sim seconds to show a success before a new episode
IDENTITY = "yam-robot"
REFUSED = 4001  # RPC error code: the arm will not make that move now
UNREACHABLE = 4002  # RPC error code: no joint configuration reaches it; nothing moved
INVALID = 4003  # RPC error code: an argument out of range
Point = Annotated[list[float] | None, "x, y, z of the tool in metres, workspace frame; default: this arm holds"]
Quat = Annotated[list[float] | None, "w, x, y, z of the tool; default: the robot picks"]
Opening = Annotated[float | None, "0 closed to 1 open, reached by the end; default: unchanged"]
Seconds = Annotated[float | None, "how long the motion takes; default: the robot picks"]


async def run() -> None:
    robot = Robot(SCHEMA)
    schema = robot.get_schema()
    (rate,) = {g.rate for g in (*schema.state.values(), *schema.action.values())}  # one loop for all groups

    # The sim lives on one thread: its GL contexts belong to the thread that made them,
    # and a reset never lands in the middle of a step.
    loop = asyncio.get_running_loop()
    sim_thread = ThreadPoolExecutor(1, thread_name_prefix="sim")

    def on_sim(fn, *args):
        return loop.run_in_executor(sim_thread, fn, *args)

    sim = await on_sim(SimYam, TASK, schema.videos)

    # RPCs: callers and agents see the docstrings and type hints; Portal checks the arguments.
    def require_control(call: RpcInvocationData) -> None:
        if call.caller_identity != robot.get_active_operator():
            raise RpcError(RpcError.NOT_AUTHORIZED, "only the active operator may call this: take control first")

    @robot.rpc
    def emergency_stop() -> str:
        """Stop both arms now: they hold where they are and ignore actions and motions until
        release_stop. Anyone may call it."""
        sim.stop()
        return "stopped"

    @robot.rpc
    def release_stop(call: RpcInvocationData) -> str:
        """Clear the emergency stop: the arms follow actions and motions again. Active operator only."""
        require_control(call)
        sim.release()
        return "released"

    # The workspace frame: x forward across the table, y to the robot's left, z up, in metres;
    # x = 0 on the line through the arm bases, y = 0 between them, z = 0 the table's surface.
    # The tool's position is the point between the fingertips; quaternions are (w, x, y, z),
    # top_down(0) = (0, 0, 1, 0) points straight down with the fingers closing along y.

    @robot.rpc
    def get_arm_states() -> dict:
        """Each arm's `position` and `quat` (the tool's), `gripper` (measured opening, 0 closed
        to 1 open), `gripper_width_m` (measured gap) and `joints` (rad); `time_s` since the
        episode began, `physics_steps` so far, and `success` once the task is detected done."""
        return sim.state()

    async def run_waypoints(waypoints: list[dict]) -> dict:
        try:
            plans, commanded = await on_sim(sim.plan_waypoints, waypoints)
        except Unreachable as e:
            raise RpcError(UNREACHABLE, str(e)) from None
        except ValueError as e:
            raise RpcError(INVALID, str(e)) from None
        moved = "; ".join(f"{side}: {name}" for side, name in plans[-1]["names"].items())
        try:
            return await sim.run_motion([(p["goal"], p["duration"]) for p in plans], commanded,
                                        moved or "grippers", len(plans))
        except Refused as e:
            raise RpcError(REFUSED, str(e)) from None

    @robot.rpc(timeout=120)
    async def move(call: RpcInvocationData, left: Point = None, right: Point = None, left_quat: Quat = None,
                   right_quat: Quat = None, left_gripper: Opening = None, right_gripper: Opening = None,
                   duration: Seconds = None) -> dict:
        """Move one or both tools, and optionally their grippers, arriving together. A
        position alone lets the robot pick the orientation: straight down where it can, tilted
        forward where it can't. Planned first: if a target is out of reach, nothing moves
        (error 4002). Returns the motion result. Active operator only."""
        require_control(call)
        return await run_waypoints([{"left": left, "right": right, "left_quat": left_quat, "right_quat": right_quat,
                                     "left_gripper": left_gripper, "right_gripper": right_gripper,
                                     "duration": duration}])

    @robot.rpc(timeout=300)
    async def move_waypoints(
        call: RpcInvocationData,
        waypoints: Annotated[list[dict], "each with move's keys: left, right, left_quat, right_quat, "
                                        "left_gripper, right_gripper, duration"],
    ) -> dict:
        """Several moves as one motion. Every waypoint is planned first: if one is out of
        reach, nothing moves (error 4002). Active operator only."""
        require_control(call)
        if not waypoints:
            raise RpcError(INVALID, "no waypoints")
        return await run_waypoints(waypoints)

    @robot.rpc(timeout=30)
    async def set_grippers(call: RpcInvocationData, left: Opening = None, right: Opening = None,
                           duration: Seconds = None) -> dict:
        """Set gripper openings without moving the arms. Without a duration, returns once the
        fingers stop (on an object, or at the opening). Active operator only."""
        require_control(call)
        openings = {side: v for side, v in (("left", left), ("right", right)) if v is not None}
        if not openings:
            raise RpcError(INVALID, "give left, right or both")
        if any(not 0 <= v <= 1 for v in openings.values()):
            raise RpcError(INVALID, "an opening is 0 to 1")
        if duration is not None:
            return await run_waypoints([{**{f"{side}_gripper": v for side, v in openings.items()}, "duration": duration}])
        try:
            return await sim.settle_grippers(openings)
        except Refused as e:
            raise RpcError(REFUSED, str(e)) from None

    @robot.rpc(timeout=120)
    async def wait(call: RpcInvocationData, seconds: Annotated[float, "how long to hold still"]) -> dict:
        """Hold still for that long. Active operator only."""
        require_control(call)
        if seconds <= 0:
            raise RpcError(INVALID, "seconds must be positive")
        try:
            return await sim.run_motion([(sim.target.copy(), seconds)], sim.hold_pose(), f"waited {seconds:g} s")
        except Refused as e:
            raise RpcError(REFUSED, str(e)) from None

    @robot.rpc(timeout=60)
    async def home(call: RpcInvocationData) -> dict:
        """Both arms to the start pose, grippers open. Active operator only."""
        require_control(call)
        goal, seconds = await on_sim(sim.home_targets)
        try:
            return await sim.run_motion([(goal, seconds)], None, "home")  # commanded in joints, not as a pose
        except Refused as e:
            raise RpcError(REFUSED, str(e)) from None

    @robot.rpc
    async def reachable(arm: Literal["left", "right"], position: list[float], quat: Quat = None) -> bool:
        """Whether `arm` can put its tool there (in that orientation, if given). Plans only:
        nothing moves and no time passes."""
        try:
            await on_sim(sim.plan, arm, position, quat)
            return True
        except Unreachable:
            return False

    @robot.rpc
    def get_task() -> dict:
        """The task this simulated robot runs, as a prompt, and how the current episode is going."""
        return {"prompt": sim.prompt, "episode_time_s": round(sim.time, 2), "success": sim.success_at is not None}

    @robot.rpc(timeout=30)
    async def reset_environment(call: RpcInvocationData, keep_arms: bool = False) -> str:
        """Start a new episode of the task: its objects placed anew and both arms back at
        their start pose (or where they are, with keep_arms). Returns the task prompt.
        Active operator only."""
        require_control(call)
        return await on_sim(sim.reset, not keep_arms)

    robot.on_active_operator_changed(lambda who: print(f"[yam] in control: {who}", flush=True))
    await robot.connect(url(), token(IDENTITY))
    print(f"[yam] '{IDENTITY}' (abc-sim, '{sim.prompt}') @ {rate:g} Hz", flush=True)

    def tick() -> tuple[dict, dict]:
        """On the sim thread: one control step, then what the robot reads and sees."""
        sim.step()
        return sim.read(), sim.render()

    def send(state: dict, frames: dict) -> None:
        ts = robot.get_time_us()
        robot.send_state(state, timestamp_us=ts)
        for name, frame in frames.items():
            robot.send_video_frame(name, frame, timestamp_us=ts)

    next_tick = loop.time()
    last = None  # the previous tick's state and frames, sent while the sim computes this one
    try:
        while True:
            # A group missing from get_actions() is stale: that arm holds its last command.
            for action in robot.get_actions().values():
                sim.command(action.values)
            stepping = on_sim(tick)
            if last:
                send(*last)
            last = await stepping

            # A success is shown a moment, then a new episode; otherwise the scene stays as it
            # is until reset_environment: an agent's episode can run long.
            if sim.success_at is not None and sim.time - sim.success_at > SUCCESS_HOLD_S:
                await on_sim(sim.reset)

            next_tick = max(next_tick + 1 / rate, loop.time())
            await asyncio.sleep(next_tick - loop.time())
    finally:
        await robot.disconnect()
        await on_sim(sim.close)
        sim_thread.shutdown()


def main() -> None:
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()
