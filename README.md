# yamkit

A simulated bimanual YAM on LiveKit Portal, and an agent that drives it by
writing Python, with a web page to watch and talk to it.

The robot is [abc-sim](https://github.com/amazon-far/abc)'s MuJoCo YAM running
`put_plastic_bottles_in_bin`, with the real rig's three cameras and their depth.
The agent runs the plan-then-one-cell loop its model was trained on: each reply
is a short plan and one Python cell, the cell runs against the robot, and the
next turn reports what it printed, the motions it made, the robot's state and
the images.

```
yamkit/
  __init__.py          LiveKit URL and tokens, from .env / .env.local
  robot/
    robot.yaml         Portal schema: two 6-joint arms with grippers, 3 cameras + depth
    sim.py             the sim: workspace frame, IK planning, motions, cameras
    main.py            yam-robot: the Portal loop and the RPCs
  agent/
    main.py            yam-agent: the LiveKit agent, one per browser tab
    cells.py           the interface cells call (robot.move, robot.look, show, done...)
    relay.py           joint states to the page, from a Portal observer
    system_prompt.txt
  observer.py          yam-observer: every stream in Rerun
  dream1.py            dream-1: a Portal operator running Dream Labs' Dream-1 policy
web/                   the page: chat and cells on the left, cameras and joints on the right
scripts/rsync_robot.sh copy this project and Portal to a GPU machine
```

## Setup

Portal v0.4 is not on PyPI yet: check it out at `../portal/portal` and build
its native library (`bash scripts/build_ffi_python.sh` there). abc-sim comes
from the ABC repo checked out at `../abc` (commit `d0832d1`).

```bash
cp .env.example .env   # LiveKit URL, key, secret and room; .env.local overrides it
```

## Run

The robot, on a Linux machine with a GPU (it renders headless with EGL):

```bash
uv sync --extra robot
uv run python ../abc/prepare.py --sim-task put_bottles   # once: the task's assets
uv run yam-robot
```

The agent and the page, in the same room:

```bash
uv sync --inexact --extra agent
uv run --inexact --extra agent yam-agent dev
cd web && pnpm install && pnpm dev   # http://localhost:5173
```

The page's dev server mints its token from the same `.env` and dispatches an
agent for each tab. `--inexact` keeps the other extras installed: without it,
`uv run` removes them from the shared `.venv`.

Optional peers:

```bash
uv run --inexact --extra observer yam-observer   # Rerun, on a machine with a display
uv run --inexact --extra dream dream-1           # needs DREAM_API_KEY
```

`scripts/rsync_robot.sh user@host` copies the project to `~/workspace/yamkit` on
the robot machine, and Portal at a pinned commit, rebuilding its native library
there when the pin moves.

## The robot's RPCs

Positions are in the workspace frame, in metres: x forward across the table,
y to the robot's left, z up; x = 0 on the line through the arm bases, y = 0
between them, z = 0 the table's surface. A tool's position is the point
between its fingertips; quaternions are (w, x, y, z), and `(0, 0, 1, 0)`
points straight down with the fingers closing along y.

| RPC | |
| --- | --- |
| `get_arm_states` | each arm's tool pose, gripper opening and width, joints; sim time, physics steps, success |
| `move {left?, right?, left_quat?, right_quat?, left_gripper?, right_gripper?, duration?}` | both arms arrive together; a position alone lets the robot pick the orientation |
| `move_waypoints {waypoints}` | several moves as one motion |
| `set_grippers {left?, right?, duration?}`, `wait {seconds}`, `home` | |
| `reachable {arm, position, quat?}` | plans only |
| `emergency_stop`, `release_stop` | anyone may stop; only the active operator releases |
| `get_task`, `reset_environment {keep_arms?}` | the task's prompt; a new episode |

Motions plan every target first: out of reach is error 4002 and nothing moves.
They return how long they took, the physics steps, each arm's tracking error
and warnings (an arm stopped short of its pose; something between the
fingers). Motions, `release_stop` and `reset_environment` are for the active
operator only.

Depth tracks (`<camera>_depth`) carry RealSense hue colorization between the
schema's `meta.min_m` and `meta.max_m`; `meta.note` says how to decode it.
