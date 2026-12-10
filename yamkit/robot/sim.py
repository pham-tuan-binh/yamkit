"""abc-sim's MuJoCo bimanual YAM running one task, seen through the rig's cameras.

Same interface as the real rig: 14 joint values in, the same three cameras out
(color, and depth colorized as a RealSense does), at the real rig's 640x480.
"""
from __future__ import annotations

import asyncio
import os
import sys

if sys.platform == "linux":
    os.environ.setdefault("MUJOCO_GL", "egl")  # headless rendering on the GPU; set before mujoco loads

import abc_sim
import mujoco
import numpy as np

SIDES = ("left", "right")
FIELDS = [f"{side}_{name}" for side in SIDES for name in (*(f"joint_{i}" for i in range(1, 7)), "gripper")]
CAMERAS = {"top": "top", "left_wrist": "left", "right_wrist": "right"}  # schema video -> sim camera


# RealSense's hue colormap, from Intel's "Depth image compression by colorization"
# whitepaper: red near, through yellow, green, cyan and blue, to magenta far.
HUE_LUT = np.stack([np.interp(np.linspace(0, 1, 1530), np.linspace(0, 1, 7), channel) for channel in (
    [255, 255, 0, 0, 0, 255, 255], [0, 255, 255, 255, 0, 0, 0], [0, 0, 0, 255, 255, 255, 0])], axis=-1).astype(np.uint8)


def realsense_hue(depth_m: np.ndarray, min_m: float, max_m: float) -> np.ndarray:
    """Depth in metres colorized as the real cameras' `rs.colorizer`: black outside [min_m, max_m]."""
    d = (depth_m - min_m) / (max_m - min_m)
    rgb = HUE_LUT[np.clip(d * (len(HUE_LUT) - 1), 0, len(HUE_LUT) - 1).astype(np.int32)]
    rgb[(d < 0) | (d > 1)] = 0
    return rgb


class Refused(Exception):
    """A move the arm will not make now: unreachable, stopped, or already moving."""


class Unreachable(Refused):
    """No joint configuration puts the arm there: nothing moved."""


# The tip of each finger, in its `*_down` body: between its two tip contact spheres.
FINGERTIP = np.array([0.0, -0.0004, 0.078])
TIP_RADIUS = 0.0006  # the contact spheres'
TOOL_SPEED = 0.2  # m/s when the robot picks a move's duration (its limit is 0.25)
TURN_SPEED = 1.5  # rad/s, the same for turning the hand
JOINT_SPEED = 1.5  # rad/s, the same for any joint
MIN_DURATION_S = 0.3
SETTLE_MAX_S = 2.0  # a motion ends once the arms are there and still, or after this long held at the end
SETTLED_RAD = 0.005  # every arm joint this close to its target and still: settled
STILL_RAD_S = 0.05  # slower than this, a joint is still
BLOCKED_HOLD_S = 0.3  # still this long but not at the target: blocked, and settled as it is
BLOCKED_M = 0.01  # this far from its commanded pose after a motion, an arm hit something
PREFER_RAD = np.radians(10)  # the hand's orientation is tried first when this close to a candidate


def quat_of(R: np.ndarray) -> np.ndarray:
    q = np.empty(4)
    mujoco.mju_mat2Quat(q, np.ascontiguousarray(R).reshape(9))
    return q


def mat_of(q) -> np.ndarray:
    R = np.empty(9)
    mujoco.mju_quat2Mat(R, np.asarray(q, float) / np.linalg.norm(q))
    return R.reshape(3, 3)


def angle_between(q1, q2) -> float:
    return float(2 * np.arccos(np.clip(abs(np.dot(q1, q2) / np.linalg.norm(q1) / np.linalg.norm(q2)), 0, 1)))


def top_down(yaw: float) -> np.ndarray:
    """Straight down, the fingers closing along y at yaw 0 and along x at yaw pi/2."""
    return np.array([0.0, -np.sin(yaw / 2), np.cos(yaw / 2), 0.0])


def tilted_forward(degrees: float) -> np.ndarray:
    """top_down(0) tilted toward +x: the fingers point (sin a, 0, -cos a)."""
    a = np.radians(degrees)
    about_y = np.array([[np.cos(a), 0, -np.sin(a)], [0, 1, 0], [np.sin(a), 0, np.cos(a)]])  # rotation by -a about y
    return quat_of(about_y @ mat_of(top_down(0)))


# Tried in order for a position-only target; the first the arm can reach is kept.
CANDIDATES = [
    (top_down(0), "straight down"), (top_down(np.pi), "straight down, rotated by pi"),
    (top_down(np.pi / 2), "straight down, rotated by pi/2"), (top_down(-np.pi / 2), "straight down, rotated by -pi/2"),
    (tilted_forward(30), "tilted 30 deg forward"), (tilted_forward(45), "tilted 45 deg forward"),
    (tilted_forward(60), "tilted 60 deg forward"), (tilted_forward(90), "pointing forward"),
]


class SimYam:
    def __init__(self, task: str, videos: dict) -> None:
        """`videos` are the schema's video tracks: each camera's size, and its depth range."""
        self.env = abc_sim.make_env(task=task, render_cameras=False)
        self.videos = videos
        self.stopped = False
        self.motion: list[np.ndarray] = []  # the 14 targets of each control step still to come
        self._renderers: dict[str, mujoco.Renderer] = {}  # per track: switching one renderer's camera is slow
        self._rendered_model: mujoco.MjModel | None = None
        self.reset()
        m = self.env.model
        self.dt = getattr(self.env, "_control_decimation", 1) * m.opt.timestep  # sim seconds per step()
        # The workspace frame: x forward across the table, y to the robot's left, z up; x = 0 on
        # the line through the arm bases, y = 0 between them, z = 0 the table's surface.
        base_x = float(self.env.data.body("left_arm").xpos[0])
        self.origin = np.array([base_x, 0.0, float(m.geom_pos[m.geom("table_plane").id][2])])
        self._calibrate()

    def _calibrate(self) -> None:
        """The tool frame in each grasp site's frame: z the way the fingers point (their
        bodies' z), y along their closing (the finger joint's slide; toward +y at the start
        pose). And where the site sits from the point between the fingertips. Measured on a
        copy of the scene with the fingers half open and level: right after a reset the
        coupled fingers have not met their constraint yet, and their midpoint is off."""
        m = self.env.model
        d = mujoco.MjData(m)
        d.qpos[:] = self.env.data.qpos
        for side in SIDES:
            d.qpos[m.joint(f"{side}_left_finger").qposadr[0]] = 0.02
            d.qpos[m.joint(f"{side}_right_finger").qposadr[0]] = -0.02
        mujoco.mj_kinematics(m, d)
        self.tool_in_site, self.site_from_tip = {}, {}
        for side in SIDES:
            site = m.site(f"{side}_grasp_site").id
            a, b = (d.body(f"{side}_{f}_down").xpos + d.body(f"{side}_{f}_down").xmat.reshape(3, 3) @ FINGERTIP
                    for f in ("lf", "rf"))
            R_site, tip = d.site_xmat[site].reshape(3, 3), (a + b) / 2
            z = sum(d.body(f"{side}_{f}_down").xmat.reshape(3, 3)[:, 2] for f in ("lf", "rf"))
            z = z / np.linalg.norm(z)
            slide = d.xaxis[m.joint(f"{side}_left_finger").id]
            y = slide - np.dot(slide, z) * z
            y = y / np.linalg.norm(y) * (1 if y[1] >= 0 else -1)
            R_tool = np.column_stack([np.cross(y, z), y, z])
            self.tool_in_site[side] = R_site.T @ R_tool
            self.site_from_tip[side] = R_site.T @ (d.site_xpos[site] - tip)

    # The episode.

    def reset(self, home_arms: bool = False) -> str:
        """A new episode of the task, its objects placed anew; the arms keep their pose,
        or go back to their start pose with `home_arms`."""
        if home_arms:
            self.env.forget_arm_state()  # the next reset starts the arms from init_q
        self.env.reset(randomize=True)
        self.target = self.env.get_state().copy()  # 14 values: what the arms are commanded
        self.success_at: float | None = None
        self.motion = []
        print(f"[sim] new episode: '{self.prompt}'", flush=True)
        return self.prompt

    @property
    def prompt(self) -> str:
        return self.env.prompt

    @property
    def time(self) -> float:
        return float(self.env.data.time)

    @property
    def physics_steps(self) -> int:
        return int(round(self.time / self.env.model.opt.timestep))

    def step(self) -> None:
        """One control tick of physics toward `target`; notes the first success."""
        if self.motion:
            self.target = self.motion.pop(0)
        _, _, _, _, info = self.env.step(self.target, render_obs=False)
        if info.get("task_success") and self.success_at is None:
            self.success_at = self.time
            print(f"[sim] success at {self.time:.1f} s", flush=True)

    # The robot, as the real rig's arms are.

    def read(self) -> dict[str, float]:
        return dict(zip(FIELDS, map(float, self.env.get_state())))

    def command(self, values: dict[str, float]) -> None:
        """Joint targets for any of FIELDS; ignored while stopped or while a motion runs."""
        if self.stopped or self.motion:
            return
        for i, name in enumerate(FIELDS):
            if name in values:
                self.target[i] = values[name]

    def stop(self) -> None:
        """Hold where the arms are, and ignore actions and motions until release()."""
        self.stopped = True
        self.motion = []
        self.target = self.env.get_state().copy()

    def release(self) -> None:
        self.stopped = False

    # The workspace frame, and the tool: its position is the point between the fingertips.

    def _tips(self, side: str) -> tuple[np.ndarray, np.ndarray]:
        d = self.env.data
        return tuple(d.body(f"{side}_{f}_down").xpos + d.body(f"{side}_{f}_down").xmat.reshape(3, 3) @ FINGERTIP
                     for f in ("lf", "rf"))

    def _gap(self, side: str, a: np.ndarray, b: np.ndarray) -> float:
        """The fingertips' gap along the fingers' slide: they can pass each other a little
        when closed on nothing, which reads 0."""
        axis = self.env.data.xaxis[self.env.model.joint(f"{side}_left_finger").id]
        return max(0.0, float(np.dot(a - b, axis)) - 2 * TIP_RADIUS)

    def tool(self, side: str) -> tuple[np.ndarray, np.ndarray]:
        """The tool's position (workspace frame) and orientation (w, x, y, z)."""
        d = self.env.data
        a, b = self._tips(side)
        R_site = d.site_xmat[self.env.model.site(f"{side}_grasp_site").id].reshape(3, 3)
        return (a + b) / 2 - self.origin, quat_of(R_site @ self.tool_in_site[side])

    def arm_state(self, side: str) -> dict:
        values = self.read()
        position, quat = self.tool(side)
        return {
            "position": [round(float(v), 4) for v in position],
            "quat": [round(float(v), 4) for v in quat],
            "gripper": round(values[f"{side}_gripper"], 4),  # measured
            "gripper_width_m": round(self._gap(side, *self._tips(side)), 4),
            "joints": [round(values[f"{side}_joint_{j}"], 4) for j in range(1, 7)],
        }

    def state(self) -> dict:
        return {**{side: self.arm_state(side) for side in SIDES}, "time_s": round(self.time, 3),
                "physics_steps": self.physics_steps, "success": self.success_at is not None}

    # Planning: inverse kinematics on a copy of the scene. Nothing moves, no time passes.

    def _solve(self, side: str, site_pos, site_quat, seed=None) -> np.ndarray:
        """This arm's six joints that put its grasp site at a world pose, by damped least
        squares from `seed` (default: where the arm is). Raises Unreachable."""
        m = self.env.model
        d = mujoco.MjData(m)
        d.qpos[:], d.mocap_pos[:], d.mocap_quat[:] = self.env.data.qpos, self.env.data.mocap_pos, self.env.data.mocap_quat
        site = m.site(f"{side}_grasp_site").id
        joints = [m.joint(f"{side}_joint{j}") for j in range(1, 7)]
        qadr = [j.qposadr[0] for j in joints]
        dadr = [j.dofadr[0] for j in joints]
        lo, hi = np.array([j.range for j in joints]).T
        if seed is not None:
            d.qpos[qadr] = seed
        jacp, jacr, quat, rot = np.empty((3, m.nv)), np.empty((3, m.nv)), np.empty(4), np.empty(3)
        for _ in range(400):
            mujoco.mj_kinematics(m, d)
            mujoco.mj_comPos(m, d)
            mujoco.mju_mat2Quat(quat, d.site_xmat[site])
            mujoco.mju_subQuat(rot, np.asarray(site_quat, float), quat)  # in the site's frame
            error = np.concatenate([site_pos - d.site_xpos[site], d.site_xmat[site].reshape(3, 3) @ rot])
            if np.linalg.norm(error[:3]) < 1e-3 and np.linalg.norm(error[3:]) < 1e-2:
                return d.qpos[qadr].copy()
            mujoco.mj_jacSite(m, d, jacp, jacr, site)
            jac = np.vstack([jacp, jacr])[:, dadr]
            dq = jac.T @ np.linalg.solve(jac @ jac.T + 1e-4 * np.eye(6), error)
            dq *= min(1.0, 0.3 / (np.linalg.norm(dq) + 1e-12))  # small steps: big ones overshoot into the limits
            d.qpos[qadr] = np.clip(d.qpos[qadr] + dq, lo, hi)
        raise Unreachable("no joint configuration reaches that pose")

    def _solve_tool(self, side: str, position, quat, seed=None) -> np.ndarray:
        R_site = mat_of(quat) @ self.tool_in_site[side].T
        site_pos = np.asarray(position, float) + self.origin + R_site @ self.site_from_tip[side]
        return self._solve(side, site_pos, quat_of(R_site), seed)

    def plan(self, side: str, position, quat=None, seed=None, now=None) -> tuple[np.ndarray, np.ndarray, str]:
        """Joints for the tool at `position` (workspace frame): turned to `quat`, or else in the
        first candidate orientation the arm reaches, its current one (`now`) first when close
        to one. Returns the joints, the orientation and its name. Raises Unreachable."""
        p = np.asarray(position, float)
        where = "(" + ", ".join(f"{v:.3f}" for v in p) + ")"
        if p[2] < 0:
            raise Unreachable(f"{side}: {where} is below the table: the grasp point needs z >= 0")
        if quat is not None:
            q = np.asarray(quat, float) / np.linalg.norm(quat)
            try:
                return self._solve_tool(side, p, q, seed), q, "as asked"
            except Unreachable:
                raise Unreachable(f"{side}: {where} is out of reach in that orientation") from None
        now = self.tool(side)[1] if now is None else now
        order = sorted(CANDIDATES, key=lambda c: 0 if angle_between(c[0], now) < PREFER_RAD else 1)
        for q, name in order:
            try:
                return self._solve_tool(side, p, q, seed), q, name
            except Unreachable:
                continue
        raise Unreachable(f"{side}: {where} is out of reach, pointing straight down or tilted forward")

    def plan_waypoints(self, waypoints: list[dict]) -> list[dict]:
        """Every waypoint planned before anything moves, each from where the last one leaves
        the arms. A waypoint: `left` / `right` positions, `left_quat` / `right_quat`,
        `left_gripper` / `right_gripper` openings, `duration` (None: the robot picks).
        Raises Unreachable, naming the waypoint, or ValueError."""
        target = self.target.copy()
        seed = {side: target[7 * i:7 * i + 6].copy() for i, side in enumerate(SIDES)}
        pose = {side: self.tool(side) for side in SIDES}
        commanded = dict(pose)
        plans = []
        for n, w in enumerate(waypoints, 1):
            goal, names, move_s = target.copy(), {}, MIN_DURATION_S
            for i, side in enumerate(SIDES):
                position, quat, opening = w.get(side), w.get(f"{side}_quat"), w.get(f"{side}_gripper")
                if position is None and quat is not None:
                    position = pose[side][0]  # turn in place
                if position is not None:
                    try:
                        joints, q, names[side] = self.plan(side, position, quat, seed[side], pose[side][1])
                    except Unreachable as e:
                        raise Unreachable(f"waypoint {n}: {e}" if len(waypoints) > 1 else str(e)) from None
                    move_s = max(move_s, np.linalg.norm(np.asarray(position) - pose[side][0]) / TOOL_SPEED,
                                 angle_between(q, pose[side][1]) / TURN_SPEED,
                                 np.max(np.abs(joints - seed[side])) / JOINT_SPEED)
                    goal[7 * i:7 * i + 6], seed[side] = joints, joints
                    pose[side] = commanded[side] = (np.asarray(position, float), q)
                if opening is not None:
                    if not 0 <= opening <= 1:
                        raise ValueError(f"{side}_gripper {opening} is outside 0 to 1")
                    move_s = max(move_s, abs(opening - target[7 * i + 6]) * 0.8)
                    goal[7 * i + 6] = opening
            duration = w.get("duration")
            if duration is not None and duration <= 0:
                raise ValueError(f"duration {duration} must be positive")
            plans.append({"goal": goal, "duration": duration or move_s, "names": names})
            target = goal
        return plans, commanded

    # Motions: the arms follow planned targets, step by step, then report how it went.

    async def run_motion(self, segments: list[tuple[np.ndarray, float]], commanded: dict | None,
                         message: str, waypoints: int = 1) -> dict:
        """Go through `segments` (14 targets, seconds each), easing in and out, then hold
        until settled. Returns the motion result: how long, how many physics steps, how far
        each arm ended from its `commanded` pose (None: no pose was commanded), and warnings.
        Raises Refused."""
        if self.stopped:
            raise Refused("emergency stop is on: call release_stop first")
        if self.motion:
            raise Refused("the arms are already moving")
        start_time, start_steps = self.time, self.physics_steps
        ticks, last = [], self.target.copy()
        for goal, seconds in segments:
            n = max(1, round(seconds / self.dt))
            ticks += [last + (goal - last) * (1 - np.cos(np.pi * k / n)) / 2 for k in range(1, n + 1)]
            last = goal
        n_moving = len(ticks)
        ticks += [last] * max(1, round(SETTLE_MAX_S / self.dt))  # held until settled, at most this long
        self.motion = ticks
        holding = len(ticks) - n_moving  # the ticks that hold the last waypoint
        while self.motion and not (len(self.motion) < holding and
                                   self._settled((holding - len(self.motion)) * self.dt >= BLOCKED_HOLD_S)):
            await asyncio.sleep(0.002)
        self.motion = []
        if self.stopped:
            raise Refused("interrupted by emergency stop")
        return self.motion_result(start_time, start_steps, commanded, message, waypoints)

    def _settled(self, blocked_ok: bool) -> bool:
        """Every arm joint still, and at its target unless `blocked_ok`: an arm against
        something stops short. Grippers aside: an object may stop them anywhere."""
        d, m = self.env.data, self.env.model
        for i, side in enumerate(SIDES):
            joints = [m.joint(f"{side}_joint{j}") for j in range(1, 7)]
            if np.max(np.abs(d.qvel[[j.dofadr[0] for j in joints]])) > STILL_RAD_S:
                return False
            q = d.qpos[[j.qposadr[0] for j in joints]]
            if not blocked_ok and np.max(np.abs(q - self.target[7 * i:7 * i + 6])) > SETTLED_RAD:
                return False
        return True

    def motion_result(self, start_time: float, start_steps: int, commanded: dict | None, message: str,
                      waypoints: int) -> dict:
        tracking, warnings, openings = {}, [], {}
        for i, side in enumerate(SIDES):
            position, quat = self.tool(side)
            want_position, want_quat = (position, quat) if commanded is None else commanded[side]
            error = float(np.linalg.norm(position - want_position))
            tracking[side] = {"pos_m": round(error, 5), "rot_rad": round(angle_between(quat, want_quat), 5)}
            if error > BLOCKED_M:
                warnings.append(f"the {side} arm is {error * 100:.1f} cm away from its commanded pose: "
                                "it may have hit something")
            measured = self.read()[f"{side}_gripper"]
            openings[side] = round(measured, 3)
            gap = self._gap(side, *self._tips(side))
            if self.target[7 * i + 6] < measured - 0.1 and gap > 0.003:
                warnings.append(f"something is between the {side} fingers: they stopped {gap * 1000:.0f} mm "
                                f"apart, commanded {self.target[7 * i + 6]:.2f}")
        return {"status": "ok", "ok": True, "message": message, "duration_s": round(self.time - start_time, 3),
                "steps": self.physics_steps - start_steps, "waypoints": waypoints, "tracking_error": tracking,
                "grippers": openings, "warnings": warnings, "state": self.state()}

    def hold_pose(self) -> dict:
        """Each arm's commanded pose when it is not moving: where it is."""
        return {side: self.tool(side) for side in SIDES}

    def home_targets(self) -> tuple[np.ndarray, float]:
        """The start pose, grippers open, and how long getting there takes."""
        goal = np.asarray(self.env.get_init_q(), float).copy()
        goal[[6, 13]] = 1.0
        return goal, max(1.0, float(np.max(np.abs(goal - self.target))) / JOINT_SPEED)

    async def settle_grippers(self, openings: dict[str, float]) -> dict:
        """Command the grippers, and wait until the fingers stop (on an object, or at the command)."""
        if self.stopped:
            raise Refused("emergency stop is on: call release_stop first")
        start_time, start_steps, commanded = self.time, self.physics_steps, self.hold_pose()
        for side, opening in openings.items():
            self.target[7 * SIDES.index(side) + 6] = float(opening)
        last, still = None, 0
        while self.time - start_time < 2.0:
            await asyncio.sleep(0.02)
            widths = [self._gap(side, *self._tips(side)) for side in openings]
            still = still + 1 if last is not None and max(abs(a - b) for a, b in zip(widths, last)) < 2e-4 else 0
            last = widths
            if still >= 5:
                break
        names = ", ".join(f"{side} gripper {v:.2f}" for side, v in openings.items())
        return self.motion_result(start_time, start_steps, commanded, names, 1)

    # The cameras.

    def render(self) -> dict[str, np.ndarray]:
        """Every schema video track: each camera in color, and its depth colorized."""
        model = self.env.model  # a reset may load a new model
        if self._rendered_model is not model:
            self._close_renderers()
            for name in CAMERAS:
                for track in (name, f"{name}_depth"):
                    size = self.videos[track]
                    self._renderers[track] = mujoco.Renderer(model, size.height, size.width)
                self._renderers[f"{name}_depth"].enable_depth_rendering()
            self._rendered_model = model
        frames = {}
        for track, renderer in self._renderers.items():
            renderer.update_scene(self.env.data, camera=CAMERAS[track.removesuffix("_depth")])
            frames[track] = renderer.render().copy()
            if track.endswith("_depth"):
                meta = self.videos[track].meta
                frames[track] = realsense_hue(frames[track], meta["min_m"], meta["max_m"])
        return frames

    def _close_renderers(self) -> None:
        for renderer in self._renderers.values():
            renderer.close()
        self._renderers.clear()

    def close(self) -> None:
        self._close_renderers()
        self.env.close()
