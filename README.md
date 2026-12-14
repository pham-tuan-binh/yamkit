# yamkit

A bimanual YAM on LiveKit Portal, simulated or real, and our post-trained model
driving it by writing Python, with a web page to watch it and give it tasks.

The robot is either [abc-sim](https://github.com/amazon-far/abc)'s MuJoCo YAM
running `put_plastic_bottles_in_bin`, or a real ABC rig: two i2rt YAM arms and
three RealSense cameras. Both offer the same RPCs, state and camera tracks, so
a caller (the agent included) can't tell them apart; `get_task` says which.
The agent runs the loop the model was trained and evaluated in (abc-halo's
`abc_code` environment, deployment mode): each reply is a short plan and one
Python cell, the cell runs against the robot, and the next turn reports what it
printed, the motions it made, the robot's state and the images, in the
harness's own words. Only the model's `done()` ends an episode, apart from a
silent cap of 20 cells and a 40 s motion budget; nothing tells the model whether
the task passed.

```
yamkit/
  __init__.py          LiveKit URL and tokens, from .env / .env.local
  robot/
    robot.yaml         Portal schema: two 6-joint arms with grippers, 3 cameras + depth
    rig.py             what both share: workspace frame, tool, IK planning, motions, results
    sim.py             abc-sim: physics, episodes, rendered cameras
    real.py            the rig: i2rt arms on CAN, RealSense cameras (cameras.py)
    main.py            yam-robot: the Portal loop and the RPCs
  agent/
    main.py            yam-agent: the LiveKit agent, one per browser tab
    cells.py           the interface cells call (robot.move, robot.look, show, done...)
    relay.py           joint states to the page, from a Portal observer
    system_prompt.txt
  observer.py          yam-observer: every stream in Rerun
  recorder.py          yam-recorder: each episode to a Rerun file, laid out as the page
  render.py            yam-render: a recorded episode to a video of the page
web/                   the page, in the look of our Space (web/DESIGN.md): the turns on the left; on the right one camera large, two beside it, the joints beneath
scripts/rsync_robot.sh copy this project and Portal to a GPU machine
```

## Setup

Portal v0.4 is not on PyPI yet: check it out at `../portal/portal` and build
its native library (`bash scripts/build_ffi_python.sh` there). abc-sim comes
from the ABC repo checked out at `../abc` (commit `d0832d1`).

```bash
cp .env.example .env   # LiveKit URL, key, secret and room; the model's endpoint; .env.local overrides it
```

The model is any OpenAI-compatible chat endpoint, set in `.env`:

```bash
LLM_BASE_URL=http://<ip>:8000/v1   # our vLLM server prints it (abc-halo/experiments/serve)
LLM_API_KEY=<the key the server was started with>
LLM_MODEL=abc-selfwin              # the served model name
# or, a model on LiveKit Inference, billed to the LiveKit project (no URL or key):
# LLM_PROVIDER=livekit
# LLM_MODEL=openai/gpt-6.2-astra   # the default with livekit
```

The agent sends what our evals send: the harness's system prompt, temperature
0.7, top-p 0.95, at most 1,536 new tokens, every image of the episode up to the
last 24. `YAM_MOTION_BUDGET_S` (default 40) is the motion time an episode gets.

## Run

The robot, on a Linux machine with a GPU (the sim renders headless with EGL):

```bash
uv sync --extra sim
uv run python ../abc/prepare.py --sim-task put_bottles   # once: the task's assets
uv run yam-robot sim
```

Or the real rig. Its plans use abc-sim's kinematic model, so it needs the ABC
checkout and its assets too:

```bash
uv sync --extra real
uv run yam-robot real --can LEFT_SERIAL RIGHT_SERIAL --cameras TOP LEFT_WRIST RIGHT_WRIST \
  --task "put the bottles in the bin"   # --can: adapter serials or canN; --cameras: RealSense serials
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
uv run --inexact --extra observer yam-recorder   # each episode to recordings/<room>-<start>.rrd
```

## Recording an episode

`yam-recorder` writes one Rerun file per episode, from a simulated or a real
robot alike: the three color cameras as JPEG, each arm's joints measured
(`observation/<field>`) and commanded (`commanded/<field>`), and the agent's
turns: `episode/task`, `turn/reply` (the model's reply with its cell),
`turn/result` (the turn it got back) and `episode/log`. Everything is on the
robot's clock (`robot_time`), so scrubbing the timeline shows the cameras,
the joints and the turn of that moment together.

```bash
rerun recordings/<file>.rrd   # opens laid out as the page
```

To make a video of it:

```bash
cd web && pnpm install && pnpm exec playwright install chromium && cd ..   # once
uv run --inexact --extra observer yam-render recordings/<file>.rrd          # writes recordings/<file>.mp4
```

The video is the web page itself replaying the episode: the turns on the left, the top camera large with the
wrist cameras beside it and the task in its corner, the joints beneath. `yam-render` takes the episode out of the
file, and `web/render.mjs` opens the page on it (`?replay=<name>`) in a headless browser and saves a picture per
step of the robot's clock. `--speed 2` plays it twice as fast, `--out` names the file; it needs `ffmpeg`.

The file carries its own layout: the turns on the left, the top camera large
with the wrist cameras beside it, the joints beneath. The agent sends the
episode's events as Portal keypoints (`yam.episode`); the recorder starts a
file on a task and closes it 2 s after the episode ends. Run it before giving
the task. The rest of the file is Portal's own recording format, depth
tracks left out.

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
They return how long they took, the clock's steps (physics steps in the sim,
control ticks on the rig), each arm's tracking error and warnings (an arm
stopped short of its pose, and stays there; something between the fingers).
Motions, `release_stop` and `reset_environment` are for the active operator
only. The E-stop holds simulated arms where they are and lets real ones go limp
under gravity compensation; on the rig, `reset_environment` moves the arms home
and leaves the table to you.

Depth tracks (`<camera>_depth`) carry RealSense hue colorization between the
schema's `meta.min_m` and `meta.max_m`; `meta.note` says how to decode it.

## License

Apache-2.0, see [LICENSE](LICENSE).
