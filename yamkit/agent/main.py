"""The agent: runs a task as the model was trained to, in text with the web page.

The loop, per task the page sends: the model replies with a short plan and one
Python block; the first block runs as a cell in a Portal CodeEnvironment,
against the trained interface (cells.py); the next user turn says what
happened. Until a cell calls done(), a reply has no code, or MAX_CELLS cells.

The page's token server dispatches one agent per browser tab into the robot's
room (LIVEKIT_ROOM). The agent reads the page's messages on `lk.chat` and
streams its replies on `lk.transcription`; it publishes each cell and its
result on `yam.code`, and joint samples on `yam.state` (relay.py). The page
calls its RPCs `yam.stop` and `yam.reset`.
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

from yamkit import token, url

AGENT_NAME = os.environ.get("YAM_AGENT_NAME", "yam-agent")  # the page dispatches this name
MODEL = "openai/gpt-6.2-astra"
HERE = Path(__file__).parent
SYSTEM_PROMPT = (HERE / "system_prompt.txt").read_text()
CELLS = (HERE / "cells.py").read_text()  # run once in the code environment
MAX_CELLS = 20
MAX_IMAGES = 24  # in a request; earlier ones become EARLIER_IMAGE
EARLIER_IMAGE = "(an earlier image, no longer shown)"
CELL_TIMEOUT_S = 300
# A code block: fenced as python, py, or with no language.
PYTHON = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)```", re.DOTALL)
NO_CELL = "Your reply had no Python block. Write the next cell: one ```python block."

logger = logging.getLogger("yam-agent")
server = AgentServer()


def state_lines(raw: dict | None) -> str:
    if raw is None:
        return "(robot state unavailable)"

    def vec(values: list[float]) -> str:
        return "[" + ", ".join(f"{v:.3f}" for v in values) + "]"

    return "\n".join(
        f"{side} arm: tool position {vec(a['position'])} m, quat (w,x,y,z) {vec(a['quat'])}, "
        f"gripper opening {a['gripper']:.2f} (0=closed, 1=open), fingertip width {a['gripper_width_m'] * 1000:.1f} mm"
        for side, a in ((s, raw[s]) for s in ("left", "right")))


def tag(camera: str, label: str | None) -> str:
    return f"[image: camera {camera}]" if label is None else f"[image: camera {camera}, {label}]"


def turn(task: str | None, cell: int, result: dict) -> tuple[str, list[tuple[str, str]]]:
    """The user turn's text, and its images as (tag, png base64): the cell's
    shown images, then the fresh top view."""
    images = [(tag(s["camera"], s["label"]), s["png"]) for s in result["shown"]]
    if task is not None:
        head = f"# Task\n{task}\n\nInitial observation (no cell has run yet)."
        top_label, ask = "auto:reset", "Write your first cell."
    else:
        shown = ", ".join(f"{s['camera']} ({s['label']})" if s["label"] is not None else s["camera"]
                          for s in result["shown"])
        motions = result.get("motions") or []
        head = "\n".join([f"# Result of cell {cell}", result["output"] or "(no output)",
                          *([f"motions ({len(motions)}):", *motions] if motions else []),
                          *([f"shown images: {shown}"] if shown else []), "fresh views after the cell: top"])
        top_label, ask = f"auto:after cell {cell}", "Write the next cell."
    if result["top"]:
        images.append((tag("top", top_label), result["top"]))
    text = f"{head}\n\n# Robot state\n{state_lines(result['state'])}\n\n{ask}"
    return text, images[:3]


class Session:
    def __init__(self, room: rtc.Room, env: CodeEnvironment) -> None:
        self.room, self.env = room, env
        self.llm = inference.LLM(MODEL)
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

    def publish_result(self, cell_id: str, text: str, images: list[tuple[str, str]], done: str | None) -> None:
        """Under a cell's card on the page: the turn the model gets back, its text and images."""
        self.publish({"t": "result", "id": cell_id, "text": text, "done": done,
                      "images": [{"tag": t, "src": f"data:image/png;base64,{png}"} for t, png in images]})

    async def set_state(self, state: str) -> None:
        await self.room.local_participant.set_attributes({"lk.agent.state": state})

    def new_episode(self) -> None:
        """Forget the episode: the next task starts from the system prompt alone."""
        self.chat = llm.ChatContext()
        self.chat.add_message(role="system", content=SYSTEM_PROMPT)

    # The loop.

    def start(self, task: str) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self.run(task))

    async def stop(self) -> str:
        if self.task is None or self.task.done():
            return "Nothing to stop."
        self.task.cancel()
        await self.env.interrupt()
        return "Stopped."

    async def run(self, task: str) -> None:
        await self.set_state("thinking")
        try:
            text, images = turn(task, 0, await self.observe("await _observe()"))
            cell_id = uuid.uuid4().hex[:12]
            self.publish({"t": "cell", "id": cell_id, "n": 0, "code": ""})  # the observation's card
            self.publish_result(cell_id, text, images, None)
            self.add_turn(text, images)
            for cell in range(1, MAX_CELLS + 1):
                code = await self.reply()
                if code is None:  # once, ask for the cell it skipped
                    self.chat.add_message(role="user", content=NO_CELL)
                    code = await self.reply()
                if code is None:
                    self.publish({"t": "notice", "text": "The agent stopped without writing a cell: "
                                  "send it a message to go on."})
                    return
                cell_id = uuid.uuid4().hex[:12]
                self.publish({"t": "cell", "id": cell_id, "n": cell, "code": code})
                result = await self.observe(f"await _cell({code!r})")
                text, images = turn(None, cell, result)
                self.publish_result(cell_id, text, images, result["done"])
                if result["done"] is not None:
                    return
                if (result.get("state") or {}).get("success"):
                    self.publish({"t": "notice", "text": "The robot detected the task as complete."})
                    return
                self.add_turn(text, images)
            self.publish({"t": "notice", "text": f"Stopped after {MAX_CELLS} cells."})
        except asyncio.CancelledError:
            self.chat.add_message(role="user", content="(The user stopped the episode.)")
            raise
        except Exception as e:
            logger.exception("episode failed")
            self.publish({"t": "notice", "text": f"Error: {e}"})
        finally:
            await self.set_state("listening")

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
        content: list[Any] = [text]
        for image_tag, png in images:
            content += [image_tag, llm.ImageContent(image=f"data:image/png;base64,{png}")]
        self.chat.add_message(role="user", content=content)

    async def reply(self) -> str | None:
        """Stream the model's reply to the page; return its first Python block."""
        text = ""
        await self.outbox.join()  # the cards before it reach the page first: the chat reads in order
        writer = await self.room.local_participant.stream_text(topic="lk.transcription")
        try:
            async with self.llm.chat(chat_ctx=self.recent_images()) as stream:
                async for chunk in stream:
                    if chunk.delta and chunk.delta.content:
                        text += chunk.delta.content
                        await writer.write(chunk.delta.content)
        finally:
            await writer.aclose()
            if text:
                self.chat.add_message(role="assistant", content=text)
        match = PYTHON.search(text)
        return match.group(1) if match else None

    def recent_images(self) -> llm.ChatContext:
        """The chat with only the last MAX_IMAGES images."""
        chat, seen = self.chat.copy(), 0
        for item in reversed(chat.items):
            if item.type == "message":
                content = list(item.content)
                for i in reversed(range(len(content))):
                    if isinstance(content[i], llm.ImageContent):
                        seen += 1
                        if seen > MAX_IMAGES:
                            content[i] = EARLIER_IMAGE
                item.content = content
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
