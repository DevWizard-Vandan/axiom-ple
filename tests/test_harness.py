"""Synthetic responses only. No competition task data or real API requests."""
import asyncio
import base64
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

os.environ.setdefault("MODEL_NAME", "gemini-4-carbon")
os.environ.setdefault("MODEL_BASE_URL", "http://127.0.0.1:9/v1")
os.environ.setdefault("MODEL_API_KEY", "synthetic-test-only")

import openai
import websockets
from websockets.asyncio.server import serve
import baseline as core
import harness
import taskbridge


class Session:
    instruction = "Create a synthetic engineering calculation memo."
    workdir = "/app"
    limits = {}
    mcp_servers = []
    final_message = ""
    remaining = 3600

    def __init__(self):
        self.logs = []

    def time_left(self): return self.remaining

    async def log(self, text): self.logs.append(text)


def reply(text="", calls=(), finish="stop"):
    r = core.Reply()
    r.text, r.finish = text, finish
    for idx, (name, args) in enumerate(calls):
        r.calls[idx] = {"name": name, "id": f"c{idx}", "arguments": json.dumps(args), "extra": {}, "function_extra": {}}
    return r


class PolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_short_task_skips_review(self):
        a = harness.AxiomAgent(Session(), "full")
        self.assertFalse(a.should_audit(1000))
        a.tool_count = 5
        self.assertTrue(a.should_audit(1000))
        self.assertFalse(a.should_audit(15))

    async def test_modes(self):
        for mode in ("baseline", "plan"):
            a = harness.AxiomAgent(Session(), mode)
            self.assertNotIn("quantity_check", [t["function"]["name"] for t in a.tools])
            a.tool_count = 50
            self.assertFalse(a.should_audit(1000))
        a = harness.AxiomAgent(Session(), "ledger")
        self.assertIn("quantity_check", [t["function"]["name"] for t in a.tools])

    async def test_review_fresh_context(self):
        s = Session(); a = harness.AxiomAgent(s, "full")
        seq = [reply(calls=[("record_evidence", {"entries": [{"id": "synthetic", "kind": "constraint", "status": "open", "claim": "check load"}]})], finish="tool_calls"),
               reply("Candidate memo."), reply("Reviewed memo; one limitation remains.")]
        seen = []
        async def complete(**kwargs):
            seen.append((a.phase, list(a.messages)))
            return seq.pop(0)
        a.complete = complete
        result = await a.run()
        self.assertIn("Reviewed memo", result)
        self.assertEqual([p for p, _ in seen], ["worker", "worker", "reviewer"])
        self.assertEqual(len(seen[-1][1]), 2)
        self.assertIn("Candidate memo", seen[-1][1][1]["content"])
        self.assertTrue(any("fresh-context" in log for log in s.logs))

    async def test_review_deadline_skipped(self):
        s = Session(); a = harness.AxiomAgent(s, "full"); a.tool_count = 4
        s.remaining = 50
        async def complete(**kwargs): return reply("Prepared output.")
        a.complete = complete
        self.assertEqual(await a.run(), "Prepared output.")
        self.assertEqual(a.phase, "worker")

    async def test_quantity_tool(self):
        a = harness.AxiomAgent(Session(), "full")
        result = await a.run_tool("quantity_check", {"checks": [{"label": "q", "actual": 1, "actual_unit": "m", "reference": 1000, "reference_unit": "mm", "relation": "eq"}]})
        self.assertEqual(json.loads(result)[0]["status"], "pass")
        self.assertTrue(a.should_audit(1000))

    async def test_stalled_tool_result(self):
        a = harness.AxiomAgent(Session(), "full")
        args = {"query": "whatever"}
        for _ in range(3): result = await a.run_tool("mcp_find", args)
        self.assertIn("Repeated identical", result)

    async def test_visual_history_bounded(self):
        with patch.object(harness, "HAS_VISION", True):
            a = harness.AxiomAgent(Session(), "full")
            for _ in range(5):
                self.assertTrue(a._queue_image(b"synthetic", "image/jpeg", "drawing"))
                a._flush_images()
            self.assertEqual(sum(isinstance(m["content"], list) for m in a.messages), 3)


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *_): pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        has_tool_result = any(m.get("role") == "tool" for m in req["messages"])
        if has_tool_result:
            delta, end = {"role": "assistant", "content": "Wrote synthetic memo."}, "stop"
        else:
            delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": "mock-call", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": "/app/memo.txt", "content": "synthetic check"})}}]}
            end = "tool_calls"
        chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": end}]},
                  {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}}]
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        for chunk in chunks:
            event = {"id": "mock", "object": "chat.completion.chunk", "created": 1, "model": core.MODEL, **chunk}
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


class WireTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_websocket_and_streaming_sdk(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True); thread.start()
        client = openai.AsyncOpenAI(base_url=f"http://127.0.0.1:{httpd.server_port}/v1", api_key="synthetic-test", max_retries=0, timeout=15)
        files, frames = {}, []
        async def handler(ws):
            await taskbridge._session(ws, lambda s: harness.AxiomAgent(s, "full").run())
        try:
            with patch.object(core, "client", client):
                async with serve(handler, "127.0.0.1", 0, ping_interval=None) as server:
                    port = server.sockets[0].getsockname()[1]
                    async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                        await ws.send(json.dumps({"type": "task", "protocol": 1, "session": "synthetic", "instruction": "Write a synthetic memo.", "workdir": "/app", "limits": {"agent_timeout_sec": 180}, "mcp_servers": []}))
                        while True:
                            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=20))
                            frames.append(msg["type"])
                            if msg["type"] == "write_file":
                                files[msg["path"]] = base64.b64decode(msg["content_b64"])
                                await ws.send(json.dumps({"type": "result", "id": msg["id"], "ok": True, "size": len(files[msg["path"]])}))
                            elif msg["type"] == "done":
                                self.assertIn("synthetic memo", msg["final_message"]); break
                            elif msg["type"] == "error":
                                self.fail(f"WebSocket error: {msg}")
            self.assertEqual(files["/app/memo.txt"], b"synthetic check")
            self.assertIn("usage", frames)
        finally:
            await client.close(); httpd.shutdown(); httpd.server_close(); thread.join(timeout=2)

    async def test_cancel_returns_done(self):
        async def worker(session):
            session.final_message = "synthetic partial result"
            await asyncio.sleep(30)
        async def handler(ws): await taskbridge._session(ws, worker)
        async with serve(handler, "127.0.0.1", 0, ping_interval=None) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "task", "protocol": 1, "session": "cancel", "instruction": "Synthetic task", "workdir": "/app", "limits": {"agent_timeout_sec": 120}, "mcp_servers": []}))
                await asyncio.sleep(.05)
                await ws.send(json.dumps({"type": "cancel"}))
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=12))
                self.assertEqual(msg["type"], "done")
                self.assertEqual(msg["final_message"], "synthetic partial result")
