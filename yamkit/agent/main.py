"""The agent: runs a task as the model was trained and evaluated, with the web page.

The loop, per task the page sends: the model replies with a short plan and one
Python block; the first block runs as a cell in a Portal CodeEnvironment,
against the trained interface (cells.py); the next user turn says what
happened, in the words of the training harness (abc-halo's `abc_code`
environment, deployment mode). Until a cell calls done(), a reply has no code,
MAX_CELLS cells (a cap the model is never told), or the motion budget runs out.
Nothing tells the model whether the task succeeded.

The model is any OpenAI-compatible chat endpoint: LLM_BASE_URL, LLM_API_KEY and
LLM_MODEL in the environment (.env), sampled as our evals sample it. With
LLM_PROVIDER=livekit it is instead a model on LiveKit Inference (LLM_MODEL, by
default openai/gpt-6.2-astra), billed to the LiveKit project, with its own sampling.

The page's token server dispatches one agent per browser tab into the robot's
room (LIVEKIT_ROOM). The agent reads the page's messages on `lk.chat` and
streams its replies on `lk.transcription`; it publishes each cell and its
result on `yam.code`, and joint samples on `yam.state` (relay.py). The page
calls its RPCs `yam.stop` and `yam.reset`. Each episode's task, replies and
results also go out as Portal keypoints, for whoever records the room (recorder.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

from livekit import rtc
from livekit.agents import AgentServer, AutoSubscribe, JobContext, cli, inference, llm
from livekit.portal import CodeEnvironment
from openai import AsyncOpenAI

from yamkit import token, url

AGENT_NAME = os.environ.get("YAM_AGENT_NAME", "yam-agent")  # the page dispatches this name
# The model: an OpenAI-compatible endpoint (our vLLM server prints its base URL and model name), or with
# LLM_PROVIDER=livekit a model on LiveKit Inference.
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "endpoint")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:8000/v1")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "EMPTY")
LLM_MODEL = os.environ.get("LLM_MODEL", "openai/gpt-6.2-astra" if LLM_PROVIDER == "livekit" else "abc-selfwin")
# What the evals sample with; the sampler filters are sent off so the server takes none from the model's own config.
SAMPLING = {"temperature": 0.7, "top_p": 0.95, "max_tokens": 1536}
EXTRA_BODY = {"top_k": -1, "min_p": 0.0, "repetition_penalty": 1.0}
HERE = Path(__file__).parent
SYSTEM_PROMPT = (HERE / "system_prompt.txt").read_text()
CELLS = (HERE / "cells.py").read_text()  # run once in the code environment
MAX_CELLS = 20  # silent: the model is never told
STEPS_PER_S = 500  # the simulator's physics rate: the harness counts motion in these steps
MOTION_BUDGET_S = float(os.environ.get("YAM_MOTION_BUDGET_S", "40"))  # the harness's 20,000 steps
MAX_IMAGES = 24  # in a request; earlier ones become EARLIER_IMAGE
EARLIER_IMAGE = "(an earlier image, no longer shown)"
CELL_TIMEOUT_S = 300
# A code block: fenced as python, py, or with no language.
PYTHON = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)```", re.DOTALL)
NO_CELL = "Your reply had no Python block. Write the next cell: one ```python block."
KEYPOINT = "yam.episode"  # the keypoints of an episode: {"t": task | cell | result | notice | end, ...}
MAX_MARK_CHARS = 20000  # a keypoint fits one data packet, about 64 KB

logger = logging.getLogger("yam-agent")
server = AgentServer()


def steps_of(seconds: float) -> int:
    return round(seconds * STEPS_PER_S)


def state_lines(raw: dict | None, seconds: float) -> str:
    """The robot state as the harness writes it (abc_rl `format_robot_state`)."""
    if raw is None:
        return "(robot state unavailable)"

    def vec(values: list[float]) -> str:
        return "[" + ", ".join(f"{v:.3f}" for v in values) + "]"

    arms = [f"- {side} arm: tool position {vec(a['position'])} m, quat (w,x,y,z) {vec(a['quat'])}, "
            f"gripper opening {a['gripper']:.2f} (0=closed, 1=open), fingertip width {a['gripper_width_m'] * 1000:.1f} mm"
            for side, a in ((s, raw[s]) for s in ("left", "right"))]
    return "\n".join([*arms, f"- sim time {seconds:.2f} s, physics steps used {steps_of(seconds)}"])


def tag(camera: str, label: str | None) -> str:
    return f"[image: camera {camera}]" if label is None else f"[image: camera {camera}, {label}]"


def feedback(cell: int, result: dict, cell_seconds: float, seconds: float) -> str:
    """What cell `cell` did, as the harness writes it (abc_rl `AbcCodeEnv._feedback`, turn counts hidden)."""
    lines = [f"Cell {cell} status: {result['status']}"]
    if result["done"] is not None:
        lines.append(f"done() called{': ' + result['done'] if result['done'] else ''}")
    if result["output"]:
        lines.append("stdout:\n" + result["output"])
    if result["error"]:
        lines.append("error:\n" + result["error"])
    motions = result.get("motions") or []
    if motions:
        lines += [f"motions ({len(motions)}):", *motions]
    budget, used = steps_of(MOTION_BUDGET_S), steps_of(seconds)
    lines.append(f"physics steps this cell: {steps_of(cell_seconds)}")
    lines.append(f"budget: physics steps {used}/{budget} used ({max(0, budget - used)} left)")
    shown = ", ".join(f"{s['camera']} ({s['label']})" if s["label"] is not None else s["camera"] for s in result["shown"])
    if shown:
        lines.append(f"shown images: {shown}")
    lines.append("fresh views after the cell: top")
    return "\n".join(lines)


def turn(task: str | None, cell: int, result: dict, cell_seconds: float, seconds: float) -> tuple[str, list[tuple[str, str]]]:
    """The user turn's text (abc_halo `first_turn_text` / `observation_text`), and its images as
    (tag, png base64): the cell's shown images, then the fresh top view. `seconds` is the
    episode's motion time so far, `cell_seconds` this cell's share."""
    images = [(tag(s["camera"], s["label"]), s["png"]) for s in result["shown"]]
    if task is not None:
        head = f"# Task\n{task}\n\nInitial observation (no cell has run yet)."
        top_label, ask = "auto:reset", "Write your first cell."
    else:
        head = f"# Result of cell {cell}\n{feedback(cell, result, cell_seconds, seconds)}"
        top_label, ask = f"auto:after cell {cell}", "Write the next cell."
    if result["top"]:
        images.append((tag("top", top_label), result["top"]))
    left = max(0, steps_of(MOTION_BUDGET_S) - steps_of(seconds))
    budget = f"Motion budget remaining: {left} physics steps (~{left / STEPS_PER_S:.1f} s of simulated motion)."
    text = f"{head}\n\n# Robot state\n{state_lines(result['state'], seconds)}\n\n# Budgets\n{budget}\n\n{ask}"
    return text, images[:3]


class Session:
    def __init__(self, room: rtc.Room, env: CodeEnvironment) -> None:
        self.room, self.env = room, env
        if LLM_PROVIDER == "livekit":
            self.inference: inference.LLM | None = inference.LLM(LLM_MODEL)
        else:
            self.inference = None
            self.llm = AsyncOpenAI(base_url=LLM_BASE_URL, api_key=LLM_API_KEY)
        self.new_episode()
        self.task: asyncio.Task | None = None
        self.outbox: asyncio.Queue[str] = asyncio.Queue()
        self.sender = asyncio.ensure_future(self._send_all())

    # To the page. One stream at a time: streams sent together can arrive out of order.

    async def _send_all(self) -> None:
        while True:
            payload = await self.outbox.get()
            try:
                await self.room.local_participant.send_text(payload, topic="yam.code")
            except Exception:
                logger.exception("could not send to the page")
            finally:
                self.outbox.task_done()

    def publish(self, event: dict[str, Any]) -> None:
        self.outbox.put_nowait(json.dumps(event))

    def publish_result(self, cell_id: str, text: str, images: list[tuple[str, str]], result: dict) -> None:
        """Under a cell on the page: the turn the model gets back, its text and images."""
        self.publish({"t": "result", "id": cell_id, "text": text, "done": result["done"], "status": result["status"],
                      "images": [{"tag": t, "src": f"data:image/png;base64,{png}"} for t, png in images]})

    async def mark(self, **event: Any) -> None:
        """A keypoint on the robot's clock, sent from the code environment: it is the Portal peer here."""
        event = {k: v[:MAX_MARK_CHARS] if isinstance(v, str) else v for k, v in event.items()}
        try:
            await self.env.run_code(f"await operator.send_keypoint({KEYPOINT!r}, {event!r})", wait_s=10)
        except Exception:
            logger.exception("could not send a keypoint")

    async def notice(self, text: str) -> None:
        self.publish({"t": "notice", "text": text})
        await self.mark(t="notice", text=text)

    async def set_state(self, state: str) -> None:
        await self.room.local_participant.set_attributes({"lk.agent.state": state})

    def new_episode(self) -> None:
        """Forget the episode: a task starts from the system prompt alone."""
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]

    # The loop.

    def start(self, task: str) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self.run(task))

    async def stop(self) -> str:
        if self.task is None or self.task.done():
            return "Nothing to stop."
        self.task.cancel()
        await self.env.interrupt()
        await self.mark(t="end", text="Stopped from the page.")
        return "Stopped."

    async def run(self, task: str) -> None:
        await self.set_state("thinking")
        stopped = False
        try:
            self.new_episode()  # every task is its own episode: a fresh conversation and interpreter
            await self.mark(t="task", text=task)
            result = await self.observe("_new_namespace()\nawait _observe()")
            seconds = 0.0  # the episode's motion time: the robot's clock also runs while the model thinks
            text, images = turn(task, 0, result, 0.0, 0.0)
            cell_id = uuid.uuid4().hex[:12]
            self.publish({"t": "cell", "id": cell_id, "n": 0, "code": ""})  # the first observation
            self.publish_result(cell_id, text, images, result)
            await self.mark(t="result", n=0, text=text, status=result["status"], done=None)
            self.add_turn(text, images)
            for cell in range(1, MAX_CELLS + 1):
                code = await self.reply()
                if code is None:  # once, ask for the cell it skipped
                    self.messages.append({"role": "user", "content": NO_CELL})
                    code = await self.reply()
                if code is None:
                    await self.notice("The model stopped without writing a cell.")
                    return
                cell_id = uuid.uuid4().hex[:12]
                self.publish({"t": "cell", "id": cell_id, "n": cell, "code": code})
                await self.mark(t="cell", n=cell, reply=self.messages[-1]["content"])
                result = await self.observe(f"await _cell({code!r})")
                seconds += result["motion_s"]
                text, images = turn(None, cell, result, result["motion_s"], seconds)
                self.publish_result(cell_id, text, images, result)
                await self.mark(t="result", n=cell, text=text, status=result["status"], done=result["done"])
                if result["done"] is not None:  # only the model ends its episode: nothing tells it the task passed
                    detected = (result.get("state") or {}).get("success")
                    if detected is not None and (await self.simulated()):
                        await self.notice("The simulator's check, read after done(): "
                                          + ("the task passed." if detected else "the task did not pass."))
                    return
                if seconds >= MOTION_BUDGET_S:
                    await self.notice(f"Stopped: the {MOTION_BUDGET_S:g} s motion budget is used up.")
                    return
                self.add_turn(text, images)
            await self.notice(f"Stopped after {MAX_CELLS} cells.")
        except asyncio.CancelledError:
            stopped = True  # stop() marks the end, once the cell is interrupted
            raise
        except Exception as e:
            logger.exception("episode failed")
            await self.notice(f"Error: {e}")
        finally:
            if not stopped:
                await self.mark(t="end")
            await self.set_state("listening")

    async def simulated(self) -> bool:
        result = await self.env.run_code("send_output({'task': await _call('get_task')})", wait_s=10)
        return any(o.type == "json" and isinstance(o.value, dict) and (o.value.get("task") or {}).get("simulated")
                   for o in result.outputs)

    async def observe(self, code: str) -> dict:
        """Run a cell (or only look) and return the result cells.py sent."""
        result = await self.env.run_code(code, wait_s=CELL_TIMEOUT_S)
        if result.running:
            await self.env.interrupt()
            raise RuntimeError(f"the cell ran past {CELL_TIMEOUT_S} s and was stopped")
        for output in result.outputs:
            if output.type == "json" and isinstance(output.value, dict) and "state" in output.value:
                return output.value
        errors = "; ".join(str(o.value) for o in result.outputs if o.type == "error")
        raise RuntimeError(errors or "the cell sent no result")

    def add_turn(self, text: str, images: list[tuple[str, str]]) -> None:
        """A user turn as the harness sends it: the text, then each image's tag and the image."""
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for image_tag, png in images:
            content += [{"type": "text", "text": image_tag},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}}]
        self.messages.append({"role": "user", "content": content})

    async def reply(self) -> str | None:
        """Stream the model's reply to the page; return its first Python block."""
        text = ""
        await self.outbox.join()  # what came before reaches the page first: the page reads in order
        writer = await self.room.local_participant.stream_text(topic="lk.transcription")
        try:
            async for delta in self.stream():
                text += delta
                await writer.write(delta)
        finally:
            await writer.aclose()
            if text:
                self.messages.append({"role": "assistant", "content": text})
        match = PYTHON.search(text)
        return match.group(1) if match else None

    async def stream(self):
        """The model's reply as it comes, from the endpoint or from LiveKit Inference."""
        if self.inference is not None:
            async with self.inference.chat(chat_ctx=chat_context(self.recent_images())) as stream:
                async for chunk in stream:
                    if chunk.delta and chunk.delta.content:
                        yield chunk.delta.content
            return
        stream = await self.llm.chat.completions.create(
            model=LLM_MODEL, messages=self.recent_images(), stream=True, extra_body=EXTRA_BODY, **SAMPLING)
        async for chunk in stream:
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                yield delta

    def recent_images(self) -> list[dict[str, Any]]:
        """The messages with only the last MAX_IMAGES images, as the harness sends them."""
        messages, seen = [], 0
        for message in reversed(self.messages):
            if isinstance(message["content"], list):
                content = list(message["content"])
                for i in reversed(range(len(content))):
                    if content[i]["type"] == "image_url":
                        seen += 1
                        if seen > MAX_IMAGES:
                            content[i] = {"type": "text", "text": EARLIER_IMAGE}
                message = {**message, "content": content}
            messages.append(message)
        return messages[::-1]


def chat_context(messages: list[dict[str, Any]]) -> llm.ChatContext:
    """OpenAI chat messages as a LiveKit ChatContext: text parts as text, image parts as images."""
    chat = llm.ChatContext()
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            chat.add_message(role=message["role"], content=content)
            continue
        parts: list[Any] = [part["text"] if part["type"] == "text" else llm.ImageContent(image=part["image_url"]["url"])
                            for part in content]
        chat.add_message(role=message["role"], content=parts)
    return chat


class Relay:
    """The observer subprocess (relay.py): its joint samples, one JSON line each, to the page."""

    def __init__(self, room: rtc.Room, identity: str) -> None:
        self.room, self.identity = room, identity
        self.process: asyncio.subprocess.Process | None = None
        self.task = asyncio.ensure_future(self.run())

    async def run(self) -> None:
        self.process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "yamkit.agent.relay", self.identity, self.room.name,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        assert self.process.stdout is not None
        while line := await self.process.stdout.readline():
            await self.room.local_participant.publish_data(line, reliable=False, topic="yam.state")

    async def close(self) -> None:
        """End of stdin: the relay leaves the room and exits. Killed if it hasn't in 3 s."""
        self.task.cancel()
        process = self.process
        if process is None or process.returncode is not None:
            return
        if process.stdin is not None:
            process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 3)
        except TimeoutError:
            process.kill()
            await process.wait()


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    page = json.loads(ctx.job.metadata or "{}").get("identity")  # the tab this agent answers
    # The robot's cameras go straight to the page: the agent subscribes to nothing.
    await ctx.connect(auto_subscribe=AutoSubscribe.SUBSCRIBE_NONE)
    # Which page this agent serves: a reloaded page must not take the previous one, still leaving.
    await ctx.room.local_participant.set_attributes({"yam.page": page or ""})
    suffix = uuid.uuid4().hex[:6]
    env = CodeEnvironment()
    session = Session(ctx.room, env)
    relay = Relay(ctx.room, f"yam-agent-observer-{suffix}")

    async def connect() -> None:
        # The chat starts at once; the robot may join later.
        waiting = False
        while True:
            try:
                # The job's room, not LIVEKIT_ROOM: the robot the page shows is the one the cells drive.
                await env.connect(url(), token(f"yam-code-env-{suffix}", ctx.room.name))
                result = await env.run_code(CELLS)
                if any(o.type == "error" for o in result.outputs):
                    raise RuntimeError(f"cells.py did not load: {result.outputs}")
                break
            except RuntimeError as e:
                await env.disconnect()
                if not waiting:
                    waiting = True
                    logger.info("waiting for the robot: %s", e)
                    session.publish({"t": "notice", "text": "No robot in the room yet: waiting for it."})
                await asyncio.sleep(5)
        if waiting:
            session.publish({"t": "notice", "text": "The robot joined."})
        await session.set_state("listening")

    connecting = asyncio.ensure_future(connect())

    def on_message(reader: rtc.TextStreamReader, sender: str) -> None:
        async def read() -> None:
            text = await reader.read_all()
            if sender != page:
                logger.info("ignored a message from %s: this agent answers %s", sender, page)
                return
            logger.info("task from the page: %r", text[:200])
            if not connecting.done():  # the task waits for the robot, not dropped
                session.publish({"t": "notice", "text": "Connecting to the robot: the task starts once it's there."})
                await asyncio.shield(connecting)
            session.start(text)

        asyncio.ensure_future(read())

    ctx.room.register_text_stream_handler("lk.chat", on_message)

    async def stop(_: rtc.RpcInvocationData) -> str:
        return await session.stop()

    async def reset(_: rtc.RpcInvocationData) -> str:
        """A new episode: stop the task, reset the robot's scene and arms, and forget the episode."""
        if not connecting.done():
            raise rtc.RpcError(1500, "not connected to the robot yet")
        await session.stop()
        result = await env.run_code(
            "_new_namespace()\nsend_output({'prompt': await _call('reset_environment', take_control=True)})", wait_s=40)
        for output in result.outputs:
            if output.type == "json" and isinstance(output.value, dict) and "prompt" in output.value:
                session.new_episode()
                return f"New episode: {output.value['prompt']}"
        errors = "; ".join(str(o.value) for o in result.outputs if o.type == "error")
        raise rtc.RpcError(1500, f"reset failed: {errors or 'no answer'}")

    ctx.room.local_participant.register_rpc_method("yam.stop", stop)
    ctx.room.local_participant.register_rpc_method("yam.reset", reset)

    def left(participant: rtc.RemoteParticipant) -> None:
        if participant.identity == page:
            ctx.shutdown("the page left")

    ctx.room.on("participant_disconnected", left)

    async def cleanup() -> None:
        connecting.cancel()
        if session.task:
            session.task.cancel()
        session.sender.cancel()
        steps = [relay.close(), env.disconnect()]
        if ctx.job.dispatch_id:  # one dispatch per tab: done with this one
            steps.append(ctx.api.agent_dispatch.delete_dispatch(ctx.job.dispatch_id, ctx.room.name))
        for step in steps:
            try:
                await step
            except Exception:
                logger.exception("cleanup failed")

    ctx.add_shutdown_callback(cleanup)


def main() -> None:
    cli.run_app(server)


if __name__ == "__main__":
    main()
