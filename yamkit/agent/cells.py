"""The interface the model was trained on, for the cells it writes.

Not imported: the agent runs this file once inside the code environment, so
`operator` and `send_output` are the environment's own. A cell sees `robot`,
`show`, `done`, `Pose`, `top_down`, `UnreachableError`, `np` and `math`, in a
namespace of its own that persists from cell to cell; only the allowed modules
import, and `open`, `eval`, `exec` and `time.sleep` are not there. Cells are
plain synchronous Python, run on a thread; the robot calls reach the
environment's event loop from there.

`await _cell(code)` runs one cell; `await _observe()` only looks. Each sends
one dict the agent builds the turn from: `status` (ok, error, unreachable or
rejected), `output` (what the cell printed), `error`, `motions` (one line
each), `motion_s` (their total time), `shown` images, the fresh `top` view, the robot's `state` and `done`.
`_new_namespace()` starts a fresh interpreter, for a new episode.
"""
import asyncio
import base64
import builtins
import contextlib
import io
import math
import threading
import time as _real_time
import traceback
import types
from types import SimpleNamespace

import numpy as np
from livekit.portal import frame_bytes_to_numpy_rgb
from PIL import Image

_rpcs = robot  # noqa: F821  # the robot's own RPCs; `robot` becomes the trained interface
UNREACHABLE = 4002  # the robot's RPC error code for a target out of reach
MAX_CELL_CHARS = 12000
MAX_OUTPUT_CHARS = 4000
MAX_SHOWN = 2
MAX_IMAGE_SIDE = 2048
ALLOWED_IMPORTS = {"math", "cmath", "numpy", "itertools", "functools", "collections", "dataclasses", "typing",
                   "random", "statistics", "json", "re", "time", "copy", "heapq", "bisect", "fractions"}


class UnreachableError(Exception):
    """The target can't be reached: nothing moved."""


_loop = None
_shown = []
_motions = []
_done = None


# The robot, through its RPCs, from the cell's thread.

def _wait(coro):
    """From the cell's thread: run `coro` on the environment's loop."""
    if _loop is None or threading.current_thread() is threading.main_thread():
        coro.close()
        raise RuntimeError("robot calls work in a cell, not in async code")
    return asyncio.run_coroutine_threadsafe(coro, _loop).result()


async def _call(method, take_control=False, **arguments):
    participant = operator.get_robot_participant()  # noqa: F821
    if participant is None:
        raise RuntimeError("no robot in the room")
    if take_control and operator.get_active_operator() != operator.identity:  # noqa: F821
        await operator.set_active_operator(operator.identity)  # noqa: F821
    try:
        return await participant.call(method, **arguments)
    except Exception as e:  # an RpcError: say which call, and why, in one line
        message = getattr(e, "message", None) or str(e) or type(e).__name__
        if getattr(e, "code", None) == UNREACHABLE:
            raise UnreachableError(message) from None
        raise RuntimeError(f"robot.{method} failed: {message}") from None


# Poses: positions are (x, y, z) tuples in the workspace frame, quaternions (w, x, y, z).

class Pose:
    """A position with an orientation."""

    def __init__(self, position, quat=(1.0, 0.0, 0.0, 0.0)):
        self.position = tuple(float(v) for v in position)
        self.quat = tuple(float(v) for v in quat)
        if len(self.position) != 3 or len(self.quat) != 4:
            raise ValueError("a Pose is a position (x, y, z) and a quat (w, x, y, z)")

    def offset(self, dx=0.0, dy=0.0, dz=0.0):
        """The same orientation, moved by (dx, dy, dz)."""
        x, y, z = self.position
        return Pose((x + dx, y + dy, z + dz), self.quat)

    def __repr__(self):
        return (f"Pose(({', '.join(f'{v:.4f}' for v in self.position)}), "
                f"({', '.join(f'{v:.4f}' for v in self.quat)}))")


def top_down(yaw=0.0):
    """Straight down: the fingers close along y at yaw 0, along x at yaw pi/2."""
    return (0.0, -math.sin(yaw / 2), math.cos(yaw / 2), 0.0)


def _state(raw):
    def arm(a):
        return SimpleNamespace(pose=Pose(a["position"], a["quat"]), gripper=a["gripper"],
                               gripper_width_m=a["gripper_width_m"], joints=tuple(a["joints"]))
    return SimpleNamespace(left=arm(raw["left"]), right=arm(raw["right"]), time_s=raw["time_s"],
                           physics_steps=raw["physics_steps"])


def _target(side, target):
    """A move's target: a position, or a Pose."""
    if target is None:
        return {}
    if isinstance(target, Pose):
        return {side: list(target.position), f"{side}_quat": list(target.quat)}
    position = [float(v) for v in target]
    if len(position) != 3:
        raise ValueError(f"{side}: a position is (x, y, z)")
    return {side: position}


def _opening(name, value):
    if value is None:
        return {}
    if not 0 <= value <= 1:
        raise ValueError(f"{name} {value} is outside 0 to 1")
    return {name: float(value)}


def _duration(value):
    if value is not None and value <= 0:
        raise ValueError(f"duration {value} must be positive")
    return {} if value is None else {"duration": float(value)}


def _waypoint(left=None, right=None, left_gripper=None, right_gripper=None, duration=None):
    return {**_target("left", left), **_target("right", right), **_opening("left_gripper", left_gripper),
            **_opening("right_gripper", right_gripper), **_duration(duration)}


def _motion(raw):
    """A motion's result; its line goes in the turn the model reads next."""
    _motions.append(raw)
    return SimpleNamespace(status=raw["status"], ok=raw["ok"], message=raw["message"],
                           duration_s=raw["duration_s"], state=_state(raw["state"]),
                           tracking_error=raw["tracking_error"])


def _motion_line(n, raw):
    errors = ", ".join(f"{side} {raw['tracking_error'][side]['pos_m'] * 1000:.1f}mm/"
                       f"{math.degrees(raw['tracking_error'][side]['rot_rad']):.1f}deg" for side in ("left", "right"))
    # Steps at the simulator's 500 per second, as in training: a real rig counts control ticks instead.
    line = (f"  {n}. {raw['status']} | {raw['duration_s']:.2f}s | {round(raw['duration_s'] * 500)} steps | "
            f"waypoints {raw['waypoints']} | tracking err {errors} | "
            f"grippers L {raw['grippers']['left']:.2f} R {raw['grippers']['right']:.2f}")
    return line + "".join(f"\n     WARNING: {warning}" for warning in raw["warnings"])


def _streams():
    """Every video the robot publishes, by name: the cameras, and their depth while it sends depth."""
    participant = operator.get_robot_participant()  # noqa: F821
    return {} if participant is None else participant.get_schema().videos


async def _look(camera):
    streams = _streams()
    if camera not in streams:
        raise ValueError(f"no camera {camera!r}: the cameras are {', '.join(streams)}")
    frame = operator.get_video_frame(camera)  # noqa: F821
    if frame is None:
        raise RuntimeError(f"no frame from {camera} yet")
    rgb = frame_bytes_to_numpy_rgb(frame.data, frame.width, frame.height).copy()
    time_s = (await _call("get_arm_states"))["time_s"]
    # meta: the stream's notes in the robot's schema; a depth stream's say how to decode it.
    return SimpleNamespace(rgb=rgb, width=frame.width, height=frame.height, camera=camera, time_s=time_s,
                           meta=dict(streams[camera].meta))


class Robot:
    """Two arms, `left` and `right`. Positions are the tool's (the point between the finger
    pads) in the workspace frame, in metres; quaternions are (w, x, y, z)."""

    def state(self):
        """The measured state; moves nothing, takes no time."""
        return _state(_wait(_call("get_arm_states")))

    def move(self, left=None, right=None, left_gripper=None, right_gripper=None, duration=None):
        """Move one or both arms (a position, or a Pose), and their grippers, arriving together."""
        waypoint = _waypoint(left, right, left_gripper, right_gripper, duration)
        if not set(waypoint) - {"duration"}:
            raise ValueError("robot.move needs a target or a gripper opening")
        return _motion(_wait(_call("move", take_control=True, **waypoint)))

    def move_waypoints(self, waypoints):
        """Several moves as one motion: each a dict with move's keys."""
        if not waypoints:
            raise ValueError("no waypoints")
        planned = [_waypoint(**w) for w in waypoints]
        return _motion(_wait(_call("move_waypoints", take_control=True, waypoints=planned)))

    def gripper(self, left=None, right=None, duration=None):
        """Set gripper openings without moving the arms."""
        openings = {**_opening("left", left), **_opening("right", right)}
        if not openings:
            raise ValueError("robot.gripper needs left, right or both")
        return _motion(_wait(_call("set_grippers", take_control=True, **openings, **_duration(duration))))

    def wait(self, seconds):
        """Hold still for that long."""
        if seconds <= 0:
            raise ValueError(f"seconds {seconds} must be positive")
        return _motion(_wait(_call("wait", take_control=True, seconds=float(seconds))))

    def home(self):
        """Both arms to the start pose, grippers open."""
        return _motion(_wait(_call("home", take_control=True)))

    def reachable(self, arm, position):
        """Whether `arm` can move there (a position, or a Pose); plans only."""
        if arm not in ("left", "right"):
            raise ValueError("arm is 'left' or 'right'")
        target = _target(arm, position)
        return bool(_wait(_call("reachable", arm=arm, position=target[arm], quat=target.get(f"{arm}_quat"))))

    def look(self, camera="top"):
        """An image from a camera; nothing moves, no time passes."""
        return _wait(_look(camera))


robot = Robot()


def show(image, label=""):
    """Attach `image` to this cell's result, at most 2 per cell."""
    label = str(label)[:200]
    rgb = np.asarray(getattr(image, "rgb", image), dtype=np.uint8)
    if rgb.ndim < 2 or rgb.shape[0] > MAX_IMAGE_SIDE or rgb.shape[1] > MAX_IMAGE_SIDE:
        raise ValueError(f"an image is at most {MAX_IMAGE_SIDE}x{MAX_IMAGE_SIDE}; this one is {rgb.shape}")
    if len(_shown) >= MAX_SHOWN:
        print(f"[show] limit of {MAX_SHOWN} images per cell reached; image '{label}' was dropped")
        return
    _shown.append((getattr(image, "camera", "image"), label or None, rgb))


def done(message=""):
    """End the episode after this cell."""
    global _done
    _done = str(message)[:2000]


# The cell's interpreter: its own namespace, the allowed imports, and no files or exec.

_time = types.ModuleType("time")
_time.__dict__.update({k: v for k, v in vars(_real_time).items() if k != "sleep"})


def _no_sleep(*_):
    raise RuntimeError("time.sleep is unavailable: use robot.wait(seconds)")


_time.sleep = _no_sleep


def _import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in ALLOWED_IMPORTS:
        raise ImportError(f"import of {name!r} is not allowed")
    if name == "time":
        return _time
    return builtins.__import__(name, globals, locals, fromlist, level)


_BUILTINS = {k: v for k, v in vars(builtins).items()
             if k not in ("open", "eval", "exec", "compile", "input", "breakpoint", "exit", "quit", "help")}
_BUILTINS["__import__"] = _import


def _new_namespace():
    """A fresh interpreter for the cells: a new episode's."""
    global _ns
    _ns = {"__builtins__": _BUILTINS, "__name__": "__main__", "robot": robot, "show": show, "done": done,
           "Pose": Pose, "top_down": top_down, "UnreachableError": UnreachableError, "np": np, "math": math}


_new_namespace()


# Running a cell, and the turn it sends back.

def _png(rgb):
    buffer = io.BytesIO()
    Image.fromarray(rgb).resize((640, 480)).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


async def _observe(output="", status="ok", error=""):
    """Send the turn: the robot's state and a fresh top view, after what the cell did."""
    result = {"status": status, "output": output, "error": error, "done": _done, "state": None, "top": None,
              "motion_s": sum(raw["duration_s"] for raw in _motions),
              "motions": [_motion_line(n, raw) for n, raw in enumerate(_motions, 1)],
              "shown": [{"camera": c, "label": label, "png": _png(rgb)} for c, label, rgb in _shown]}
    try:
        result["state"] = await _call("get_arm_states")
    except Exception as e:  # noqa: BLE001
        result["state_error"] = str(e)
    try:
        frame = operator.get_video_frame("top")  # noqa: F821
        result["top"] = _png(frame_bytes_to_numpy_rgb(frame.data, frame.width, frame.height))
    except Exception as e:  # noqa: BLE001
        result["top_error"] = str(e)
    send_output(result)  # noqa: F821


async def _cell(code):
    """Run one cell on a thread, capturing what it prints, then send its turn."""
    global _loop, _shown, _motions, _done
    _loop, _shown, _motions, _done = asyncio.get_running_loop(), [], [], None
    if len(code) > MAX_CELL_CHARS:
        await _observe(status="rejected", error=f"the cell is {len(code)} characters; a cell is at most {MAX_CELL_CHARS}")
        return
    printed = io.StringIO()

    def run():
        with contextlib.redirect_stdout(printed):
            exec(compile(code, "<cell>", "exec"), _ns)

    status, error = "ok", ""
    try:
        await asyncio.to_thread(run)
    except Exception as e:  # noqa: BLE001
        # Only the cell's own lines, then the error: the interface's frames are noise to the model.
        frames = [f for f in traceback.extract_tb(e.__traceback__) if f.filename == "<cell>"]
        lines = code.splitlines()
        trace = "".join(f'  File "<cell>", line {f.lineno}\n    {lines[f.lineno - 1].strip()}\n'
                        for f in frames if f.lineno and f.lineno <= len(lines))
        status = "unreachable" if isinstance(e, UnreachableError) else "error"
        error = f"Traceback (most recent call last):\n{trace}" + "".join(traceback.format_exception_only(type(e), e)).rstrip()
    output = printed.getvalue().rstrip()
    if len(output) > MAX_OUTPUT_CHARS:
        output = output[:MAX_OUTPUT_CHARS] + f"\n... (output cut at {MAX_OUTPUT_CHARS} characters)"
    await _observe(output, status, error)
