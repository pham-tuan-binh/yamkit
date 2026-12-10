"""The real YAM rig: two i2rt arms on CAN and three RealSense cameras.

Its kinematics are abc-sim's: the rig is an ABC setup (the arms 0.62 m apart,
the cameras where abc-sim has them), so the workspace frame, the tool and the
plans are the sim's. That model comes from the ABC checkout next to this
project, `../abc`, with its assets downloaded (`prepare.py`).
"""
from __future__ import annotations

import time
from pathlib import Path

import mujoco
import numpy as np
from i2rt.robots.get_robot import get_yam_robot
from i2rt.robots.utils import ArmType, GripperType

from yamkit import ROOT

from .cameras import RealSenseCamera
from .rig import SIDES, Rig

KINEMATICS = ROOT.parent / "abc/abc_sim/models/yam_bimanual_empty.xml"
# The start pose: abc-sim's init_q for the real rig (abc_sim/config.py), left then right.
INIT_Q = [-0.20656902, 0.47283894, 0.99431604, -0.7043946, -0.30842298, -0.32864118, 0.9987507,
          0.20160982, 0.39005876, 1.1182956, -0.8726253, 0.13332571, 0.42629892, 0.9895317]


def can_interface(serial: str) -> str:
    """The SocketCAN interface (can0, ...) of the USB adapter with this serial."""
    for net in Path("/sys/class/net").glob("can*"):
        if (net / "device/../serial").read_text().strip() == serial:
            return net.name
    raise RuntimeError(f"no CAN interface for adapter serial {serial}")


class RealRig(Rig):
    init_q = np.array(INIT_Q)

    def __init__(self, can: list[str], grippers: list[str], cameras: dict[str, str], videos: dict,
                 rate: float, task: str) -> None:
        """`can`: each arm's adapter serial or interface, left then right; `cameras`: schema
        video -> RealSense serial; `task`: what get_task reports."""
        super().__init__()
        if not KINEMATICS.exists():
            raise RuntimeError(f"no {KINEMATICS}: check out the ABC repo next to this project")
        self.use_model(mujoco.MjModel.from_xml_path(str(KINEMATICS)))
        self.dt, self.prompt = 1 / rate, task
        self.cameras = {name: RealSenseCamera(serial, videos[name], videos[f"{name}_depth"])
                        for name, serial in cameras.items()}
        self._can, self._grippers = can, grippers
        self.arms: dict = {}
        self._start, self._ticks = time.monotonic(), 0

    @property
    def time(self) -> float:
        return time.monotonic() - self._start

    @property
    def steps(self) -> int:
        """Control ticks: a real robot has no physics steps."""
        return self._ticks

    def start(self) -> None:
        """Energize the arms: only once connected, or their control threads time the motors
        out while start-up holds the interpreter. They start compliant (gravity
        compensation) and stiffen at the first command."""
        self.arms = {side: get_yam_robot(channel=can if can.startswith("can") else can_interface(can),
                                         arm_type=ArmType("yam"), gripper_type=GripperType(gripper))
                     for side, can, gripper in zip(SIDES, self._can, self._grippers)}
        self.sense(self._measure())
        self.hold_here()

    def _measure(self) -> np.ndarray:
        return np.concatenate([self.arms[side].get_joint_pos() for side in SIDES])

    def reset(self, home_arms: bool = False) -> str:
        """A new episode: its clock restarts. Nothing on the table moves; the arms go home
        through a motion (main.py), not here."""
        self._start, self._ticks, self._last = time.monotonic(), 0, None
        return self.prompt

    def tick(self, actions: list[dict[str, float]]) -> tuple[dict, dict]:
        """Command the arms, then read them and the cameras."""
        target = self.advance(actions)
        if self.commanded and not self.stopped:
            for i, side in enumerate(SIDES):
                self.arms[side].command_joint_pos(target[7 * i:7 * i + 7])
        self._ticks += 1
        self.sense(self._measure())
        frames = {}
        for name, camera in self.cameras.items():
            if new := camera.read():
                frames[name], frames[f"{name}_depth"] = new
        return self.read(), frames

    def stop(self) -> None:
        """The arms go limp under gravity compensation until release()."""
        super().stop()
        for arm in self.arms.values():
            arm.enter_gravity_comp_idle()

    def close(self) -> None:
        for device in (*self.arms.values(), *self.cameras.values()):
            device.close()
