"""A RealSense camera by serial: color, and depth aligned to it."""
from __future__ import annotations

import numpy as np
import pyrealsense2 as rs

HUE = 9  # rs.colorizer color scheme that survives lossy video codecs


class RealSenseCamera:
    def __init__(self, serial: str, color, depth) -> None:
        """`color` and `depth` are the schema's two video tracks for this camera."""
        config = rs.config()
        config.enable_device(serial)
        config.enable_stream(rs.stream.color, color.width, color.height, rs.format.rgb8, int(color.rate))
        config.enable_stream(rs.stream.depth, color.width, color.height, rs.format.z16, int(color.rate))
        self._pipeline = rs.pipeline()
        self._pipeline.start(config)
        self._align = rs.align(rs.stream.color)
        self._colorizer = rs.colorizer(HUE)
        self._colorizer.set_option(rs.option.histogram_equalization_enabled, 0)
        self._colorizer.set_option(rs.option.min_distance, depth.meta["min_m"])
        self._colorizer.set_option(rs.option.max_distance, depth.meta["max_m"])

    def read(self) -> tuple[np.ndarray, np.ndarray] | None:
        """The newest (color, depth) as (H, W, 3) RGB, or None if nothing new arrived."""
        frames = self._pipeline.poll_for_frames()
        if not frames:
            return None
        frames = self._align.process(frames)
        color, depth = frames.get_color_frame(), frames.get_depth_frame()
        if not color or not depth:
            return None
        rgb = np.asanyarray(color.get_data()).copy()
        return rgb, np.asanyarray(self._colorizer.colorize(depth).get_data()).copy()

    def close(self) -> None:
        self._pipeline.stop()
