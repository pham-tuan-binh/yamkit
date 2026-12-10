"""The simulated YAM: abc-sim's MuJoCo bimanual YAM running one task, seen
through the real rig's cameras (color, and depth colorized as a RealSense does).
"""
from __future__ import annotations

import os
import sys

if sys.platform == "linux":
    os.environ.setdefault("MUJOCO_GL", "egl")  # headless rendering on the GPU; set before mujoco loads

import abc_sim
import mujoco
import numpy as np

from .rig import Rig

TASK = "put_plastic_bottles_in_bin"
SUCCESS_HOLD_S = 3  # sim seconds to show a success before a new episode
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


class SimRig(Rig):
    def __init__(self, videos: dict) -> None:
        """`videos` are the schema's video tracks: each camera's size, and its depth range."""
        super().__init__()
        self.env = abc_sim.make_env(task=TASK, render_cameras=False)
        self.videos = videos
        self._renderers: dict[str, mujoco.Renderer] = {}  # per track: switching one renderer's camera is slow
        self._rendered_model: mujoco.MjModel | None = None
        self.init_q = self.env.get_init_q()
        self.reset()

    @property
    def dt(self) -> float:
        return getattr(self.env, "_control_decimation", 1) * self.env.model.opt.timestep

    @property
    def time(self) -> float:
        return float(self.env.data.time)

    @property
    def steps(self) -> int:
        return int(round(self.time / self.env.model.opt.timestep))

    @property
    def prompt(self) -> str:
        return self.env.prompt

    def reset(self, home_arms: bool = False) -> str:
        """A new episode of the task, its objects placed anew; the arms keep their pose,
        or go back to their start pose with `home_arms`."""
        if home_arms:
            self.env.forget_arm_state()  # the next reset starts the arms from init_q
        self.env.reset(randomize=True)
        if getattr(self, "model", None) is not self.env.model:  # a reset may load a new model
            self.use_model(self.env.model)
        self.success, self.success_at = False, None
        self._last = None  # the clock restarted: no speed across it
        self.sense(self.env.get_state())
        self.hold_here()
        print(f"[sim] new episode: '{self.prompt}'", flush=True)
        return self.prompt

    def start(self) -> None:
        pass

    def tick(self, actions: list[dict[str, float]]) -> tuple[dict, dict]:
        """One control step of physics; returns what the robot reads and sees."""
        _, _, _, _, info = self.env.step(self.advance(actions), render_obs=False)
        self.sense(self.env.get_state())
        if info.get("task_success") and self.success_at is None:
            self.success, self.success_at = True, self.time
            print(f"[sim] success at {self.time:.1f} s", flush=True)
        # A success is shown a moment, then a new episode; otherwise the scene stays as it is
        # until reset_environment: an agent's episode can run long.
        if self.success_at is not None and self.time - self.success_at > SUCCESS_HOLD_S and not self.motion:
            self.reset()
        return self.read(), self.render()

    def render(self) -> dict[str, np.ndarray]:
        """Every schema video track: each camera in color, and its depth colorized."""
        model = self.env.model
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
