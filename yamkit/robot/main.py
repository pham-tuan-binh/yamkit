"""The YAM over a LiveKit Portal session, simulated or real, with one interface.

`yam-robot sim`: abc-sim's MuJoCo YAM; a new episode starts once the task
succeeds, or on reset_environment. `yam-robot real --can ... --cameras ...`: the
rig. Each tick: command the arms (a motion's next target, else the active
operator's latest action), then send state and every camera, color and depth.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Literal

from livekit.portal import Robot, RpcError, RpcInvocationData

from yamkit import token, url

from .rig import Refused, Rig, Unreachable

SCHEMA = Path(__file__).with_name("robot.yaml")
CAMERAS = ("top", "left_wrist", "right_wrist")  # --cameras order
IDENTITY = "yam-robot"
REFUSED = 4001  # RPC error code: the arm will not make that move now
UNREACHABLE = 4002  # RPC error code: no joint configuration reaches it; nothing moved
INVALID = 4003  # RPC error code: an argument out of range
Point = Annotated[list[float] | None, "x, y, z of the tool in metres, workspace frame; default: this arm holds"]
Quat = Annotated[list[float] | None, "w, x, y, z of the tool; default: the robot picks"]
Opening = Annotated[float | None, "0 closed to 1 open, reached by the end; default: unchanged"]
Seconds = Annotated[float | None, "how long the motion takes; default: the robot picks"]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    rigs = p.add_subparsers(dest="rig", required=True)
    rigs.add_parser("sim", help="abc-sim's MuJoCo YAM")
    real = rigs.add_parser("real", help="the rig: i2rt arms and RealSense cameras")
    real.add_argument("--can", nargs=2, required=True, metavar=("LEFT", "RIGHT"),
                      help="CAN adapter serials or interface names")
    real.add_argument("--cameras", nargs=3, required=True, metavar=CAMERAS, help="RealSense serials")
    real.add_argument("--grippers", nargs=2, default=["linear_4310", "linear_4310"], metavar=("LEFT", "RIGHT"))
    real.add_argument("--task", default="", help="the task get_task reports")
    return p.parse_args()


def make_rig(args: argparse.Namespace, videos: dict, rate: float) -> Rig:
    if args.rig == "sim":
        from .sim import SimRig
        return SimRig(videos)
    from .real import RealRig
    return RealRig(args.can, args.grippers, dict(zip(CAMERAS, args.cameras)), videos, rate, args.task)


async def run(args: argparse.Namespace) -> None:
    robot = Robot(SCHEMA)
    schema = robot.get_schema()
    (rate,) = {g.rate for g in (*schema.state.values(), *schema.action.values())}  # one loop for all groups

    # The rig lives on one thread: the sim's GL contexts belong to the thread that made
    # them, and a reset or a plan never lands in the middle of a tick.
    loop = asyncio.get_running_loop()
    rig_thread = ThreadPoolExecutor(1, thread_name_prefix="rig")

    def on_rig(fn, *args):
        return loop.run_in_executor(rig_thread, fn, *args)

    rig = await on_rig(make_rig, args, schema.videos, rate)

    # RPCs: callers and agents see the docstrings and type hints; Portal checks the arguments.
    def require_control(call: RpcInvocationData) -> None:
        if call.caller_identity != robot.get_active_operator():
            raise RpcError(RpcError.NOT_AUTHORIZED, "only the active operator may call this: take control first")

    @robot.rpc
    def emergency_stop() -> str:
        """Stop both arms now, and ignore actions and motions until release_stop: simulated
        arms hold where they are, real ones go limp under gravity compensation. Anyone may
        call it."""
        rig.stop()
        return "stopped"

    @robot.rpc
    def release_stop(call: RpcInvocationData) -> str:
        """Clear the emergency stop: the arms follow actions and motions again. Active operator only."""
        require_control(call)
        rig.release()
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
        return rig.state()

    async def run_waypoints(waypoints: list[dict]) -> dict:
        try:
            plans, commanded = await on_rig(rig.plan_waypoints, waypoints)
        except Unreachable as e:
            raise RpcError(UNREACHABLE, str(e)) from None
        except ValueError as e:
            raise RpcError(INVALID, str(e)) from None
        moved = "; ".join(f"{side}: {name}" for side, name in plans[-1]["names"].items())
        try:
            return await rig.run_motion([(p["goal"], p["duration"]) for p in plans], commanded,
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
            return await rig.settle_grippers(openings)
        except Refused as e:
            raise RpcError(REFUSED, str(e)) from None

    @robot.rpc(timeout=120)
    async def wait(call: RpcInvocationData, seconds: Annotated[float, "how long to hold still"]) -> dict:
        """Hold still for that long. Active operator only."""
        require_control(call)
        if seconds <= 0:
            raise RpcError(INVALID, "seconds must be positive")
        try:
            return await rig.run_motion([(rig.target.copy(), seconds)], rig.hold_pose(), f"waited {seconds:g} s")
        except Refused as e:
            raise RpcError(REFUSED, str(e)) from None

    @robot.rpc(timeout=60)
    async def home(call: RpcInvocationData) -> dict:
        """Both arms to the start pose, grippers open. Active operator only."""
        require_control(call)
        goal, seconds = await on_rig(rig.home_targets)
        try:
            return await rig.run_motion([(goal, seconds)], None, "home")  # commanded in joints, not as a pose
        except Refused as e:
            raise RpcError(REFUSED, str(e)) from None

    @robot.rpc
    async def reachable(arm: Literal["left", "right"], position: list[float], quat: Quat = None) -> bool:
        """Whether `arm` can put its tool there (in that orientation, if given). Plans only:
        nothing moves and no time passes."""
        try:
            await on_rig(rig.plan, arm, position, quat)
            return True
        except Unreachable:
            return False

    @robot.rpc
    def get_task() -> dict:
        """The task, as a prompt; whether this robot is simulated; how the episode is going."""
        return {"prompt": rig.prompt, "simulated": args.rig == "sim", "episode_time_s": round(rig.time, 2),
                "success": rig.success}

    @robot.rpc(timeout=60)
    async def reset_environment(call: RpcInvocationData, keep_arms: bool = False) -> str:
        """Start a new episode: both arms back at their start pose (or where they are, with
        keep_arms), and in simulation the objects placed anew. Returns the task prompt.
        Active operator only."""
        require_control(call)
        prompt = await on_rig(rig.reset, args.rig == "sim" and not keep_arms)
        if args.rig == "real" and not keep_arms:  # real arms get there by moving
            goal, seconds = await on_rig(rig.home_targets)
            try:
                await rig.run_motion([(goal, seconds)], None, "home")
            except Refused as e:
                raise RpcError(REFUSED, str(e)) from None
        return prompt

    robot.on_active_operator_changed(lambda who: print(f"[yam] in control: {who}", flush=True))
    await robot.connect(url(), token(IDENTITY))
    await on_rig(rig.start)
    print(f"[yam] '{IDENTITY}' ({args.rig}, '{rig.prompt}') @ {rate:g} Hz", flush=True)

    def send(state: dict, frames: dict) -> None:
        ts = robot.get_time_us()
        robot.send_state(state, timestamp_us=ts)
        for name, frame in frames.items():
            robot.send_video_frame(name, frame, timestamp_us=ts)

    next_tick = loop.time()
    last = None  # the previous tick's state and frames, sent while the rig computes this one
    try:
        while True:
            # A group missing from get_actions() is stale: that arm holds its last command.
            ticking = on_rig(rig.tick, [action.values for action in robot.get_actions().values()])
            if last:
                send(*last)
            last = await ticking
            next_tick = max(next_tick + 1 / rate, loop.time())
            await asyncio.sleep(next_tick - loop.time())
    finally:
        await robot.disconnect()
        await on_rig(rig.close)
        rig_thread.shutdown()


def main() -> None:
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run(parse_args()))


if __name__ == "__main__":
    main()
