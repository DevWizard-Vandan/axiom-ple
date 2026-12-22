"""Synthetic responses only. No competition task data or real API requests."""
import asyncio
import base64
import json
import io
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("MODEL_NAME", "gemini-4-carbon")
os.environ.setdefault("MODEL_BASE_URL", "http://127.0.0.1:9/v1")
os.environ.setdefault("MODEL_API_KEY", "synthetic-test-only")

import openai
import httpx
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

    async def test_rolling_context_retains_brief_and_valid_tool_pairs(self):
        s = Session(); a = harness.AxiomAgent(s, "full")
        a.rolling_context = True
        a.compact_at = lambda: 3300
        a.brief = "Requested: report.csv with calculated loads. Source revision R3."
        a.brief_path = "/app/task.md"
        first = [{"role": "system", "content": "Synthetic policy"}, {"role": "user", "content": s.instruction}]
        a.messages = list(first)
        for i in range(10):
            r = reply(calls=[("bash", {"command": f"echo {i}"})], finish="tool_calls")
            r.calls[0]["id"] = f"unique-{i}"
            a.messages.extend([r.message(), {"role": "tool", "tool_call_id": f"unique-{i}", "content": "synthetic evidence " * 500}])
        before = a.estimate_prompt_tokens()
        self.assertTrue(await a.compact())
        self.assertLess(a.estimate_prompt_tokens(), before)
        self.assertEqual(a.messages[:2], first)
        self.assertIn(a.brief, a.messages[2]["content"])
        ids = {c["id"] for m in a.messages for c in m.get("tool_calls", [])}
        self.assertEqual(ids, {m["tool_call_id"] for m in a.messages if m["role"] == "tool"})
        self.assertIn("unique-9", ids)
        self.assertTrue(any("rolling context" in log for log in s.logs))

    async def test_explicit_incomplete_final_gets_recovery(self):
        s = Session(); a = harness.AxiomAgent(s, "plan")
        seq = [reply("No deliverables created (budget exhaustion)."),
               reply(calls=[("write_file", {"path": "report.csv", "content": "synthetic"})], finish="tool_calls"),
               reply("Created report.csv and verified its content.")]
        async def complete(**kwargs): return seq.pop(0)
        async def run_tool(name, args): return "report.csv now holds 9 bytes"
        a.complete = complete
        a.run_tool = run_tool
        self.assertIn("Created report.csv", await a.run())
        self.assertEqual(a.recoveries, 1)
        self.assertTrue(any("incomplete-deliverable recovery" in log for log in s.logs))

    async def test_pdf_read_uses_bounded_text_extraction(self):
        a = harness.AxiomAgent(Session(), "full")
        seen = []
        async def bash(command, timeout_sec):
            seen.append(command)
            return "exit code 0\nExtracted page text"
        a.bash = bash
        out = await a.read_file("drawings/synthetic PDF.pdf")
        self.assertIn("pages 1–4", out)
        self.assertIn("pdftotext -f 1 -l 4", seen[0])
        self.assertIn("'/app/drawings/synthetic PDF.pdf'", seen[0])

    async def test_brief_pinned_and_repeated_nonconsecutive_read_nudged(self):
        a = harness.AxiomAgent(Session(), "full")
        async def read_file(path): return "Original task requirements" if path.endswith("task.md") else "Other evidence"
        a.read_file = read_file
        await a.run_tool("read_file", {"path": "task.md"})
        await a.run_tool("read_file", {"path": "other.txt"})
        result = await a.run_tool("read_file", {"path": "task.md"})
        self.assertEqual(a.brief, "Original task requirements")
        self.assertIn("Identical result seen earlier", result)

    async def test_registered_missing_output_triggers_recovery(self):
        s = Session(); a = harness.AxiomAgent(s, "plan")
        a.set_deliverables([{"path":"submission.zip", "members":["report.csv"]}])
        states = [[{"path":"/app/submission.zip", "status":"fail"}], [{"path":"/app/submission.zip", "status":"pass"}]]
        async def verify(): return states.pop(0)
        a.verify_deliverables = verify
        seq = [reply("Finished the task."), reply("Created and verified submission.zip.")]
        async def complete(**kwargs): return seq.pop(0)
        a.complete = complete
        self.assertIn("Created and verified", await a.run())
        self.assertEqual(a.recoveries, 1)

    async def test_credit_guard_stops_before_request(self):
        a = harness.AxiomAgent(Session(), "full")
        a.cost_limit, a.cost_estimate = 0.01, 0.009
        a.input_price, a.output_price = .77, 2.42
        with patch.object(core.Agent, "stream") as request:
            with self.assertRaises(core.OutOfTime):
                await a.stream([{"role":"user", "content":"synthetic"}], "auto", 0)
            request.assert_not_called()

    async def test_credit_guard_accounts_reported_usage(self):
        a = harness.AxiomAgent(Session(), "full")
        a.cost_limit, a.input_price, a.output_price = 4, .77, 2.42
        response = reply("ok")
        response.usage = SimpleNamespace(prompt_tokens=1000, completion_tokens=100)
        with patch.object(core.Agent, "stream", return_value=response):
            self.assertEqual(await a.stream([{"role":"user", "content":"synthetic"}], "auto", 0), response)
        self.assertAlmostEqual(a.cost_estimate, (1000*.77+100*2.42)/1e6)

    async def test_request_quota_counts_attempts(self):
        a = harness.AxiomAgent(Session(), "full")
        a.request_limit = 1
        with patch.object(core.Agent, "stream", return_value=reply("ok")) as request:
            await a.stream([], "auto", 0)
            with self.assertRaises(core.OutOfTime):
                await a.stream([], "auto", 0)
            self.assertEqual(request.call_count, 1)

    async def test_rate_limit_can_stop_free_tier_session(self):
        a = harness.AxiomAgent(Session(), "full")
        a.abort_on_quota = True
        failure = openai.RateLimitError("synthetic quota", response=httpx.Response(429, request=httpx.Request("POST", "http://localhost")), body=None)
        with patch.object(core.Agent, "stream", side_effect=failure) as request:
            for _ in range(2):
                with self.assertRaises(core.OutOfTime):
                    await a.stream([], "auto", 0)
            self.assertEqual(request.call_count, 1)
            self.assertTrue(a.quota_blocked)

    async def test_pacing_respects_deadline(self):
        a = harness.AxiomAgent(Session(), "full")
        a.min_call_interval = 30
        with patch.object(core.Agent, "stream", return_value=reply("ok")) as request:
            await a.stream([], "auto", 0)
            a.session.remaining = 6
            with self.assertRaises(core.OutOfTime):
                await a.stream([], "auto", 0)
            self.assertEqual(request.call_count, 1)

    async def test_watchdog_cancels_and_reduces_budget_then_blocks(self):
        a = harness.AxiomAgent(Session(), "full")
        a.local_call_limit = .01
        a.output_ceiling = 4096
        a.effort = {"reasoning_effort": "medium"}
        a.session.final_message = "previous"
        cancelled = []
        async def slow(*args):
            try:
                await asyncio.sleep(1)
            finally:
                a.session.final_message = "partial from cancelled stream"
                cancelled.append(True)
        with patch.object(core.Agent, "stream", side_effect=slow) as request:
            with self.assertRaises(core.StreamCut):
                await a.stream([], "auto", 0)
            self.assertEqual(a.session.final_message, "previous")
            self.assertEqual(a.output_ceiling, 2048)
            self.assertEqual(a.effort["reasoning_effort"], "low")
            with self.assertRaises(core.OutOfTime):
                await a.stream([], "auto", 0)
            with self.assertRaises(core.OutOfTime):
                await a.stream([], "auto", 0)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(len(cancelled), 2)
            self.assertEqual(a.session.final_message, "previous")

    async def test_cancelled_chat_stream_exits_sdk_context(self):
        a = harness.AxiomAgent(Session(), "full")
        a.responses = False
        a.local_call_limit = .01
        class SlowStream:
            closed = False
            async def __aenter__(self): return self
            async def __aexit__(self, *exc): self.closed = True
            def __aiter__(self): return self
            async def __anext__(self):
                await asyncio.sleep(1)
                raise StopAsyncIteration
        stream = SlowStream()
        with patch.object(core.client.chat.completions, "create", new_callable=AsyncMock, return_value=stream):
            with self.assertRaises(core.StreamCut):
                await a.stream([], "auto", 0)
        self.assertTrue(stream.closed)

    async def test_three_truncated_replies_without_tools_stop(self):
        a = harness.AxiomAgent(Session(), "full")
        a.local_call_limit = 240
        with patch.object(a, "complete", side_effect=[reply("partial", finish="length") for _ in range(3)]) as complete:
            result = await a.run()
        self.assertEqual(complete.call_count, 3)
        self.assertIn("repeated output truncation", result)

    async def test_delivery_first_recovery_forces_tool_without_partial_history(self):
        a = harness.AxiomAgent(Session(), "full")
        a.delivery_first = True
        a.local_call_limit = 240
        a.local_wall_limit = 2700
        a.output_ceiling = 6144
        a.recovery_output_cap = 8192
        a.effort = {"reasoning_effort": "medium"}
        a.should_audit = lambda left: False
        truncated = reply("UNFINISHED TEXT", finish="length")
        steps = iter([truncated, reply(calls=[("write_file", {"path":"result.txt", "content":"synthetic result"})], finish="tool_calls"), reply("Delivered result.txt")])
        choices = []
        async def complete(**kwargs):
            choices.append(kwargs["tool_choice"])
            if len(choices) == 2:
                self.assertEqual(a.output_ceiling, 8192)
                self.assertEqual(a.effort["reasoning_effort"], "low")
                self.assertNotIn("UNFINISHED TEXT", json.dumps(a.messages))
                self.assertIn("minutes in total", a.messages[0]["content"])
                self.assertNotIn("60 minutes in total", a.messages[0]["content"])
            return next(steps)
        a.complete = complete
        with patch.object(a, "run_tool", return_value="synthetic output written") as run_tool:
            result = await a.run()
        self.assertEqual(choices, ["auto", "required", "auto"])
        run_tool.assert_awaited_once()
        self.assertEqual(result, "Delivered result.txt")

    async def test_local_context_cap_overrides_provider_quarter_floor(self):
        a = harness.AxiomAgent(Session(), "full")
        a.context_window = 262144
        a.local_context_target = 24000
        self.assertEqual(a.compact_at(), 24000)
        self.assertLessEqual(a._planning_time_left(), a.session.remaining)

    async def test_official_deadline_not_treated_as_local_retry(self):
        a = harness.AxiomAgent(Session(), "full")
        a.local_call_limit = 240
        with patch.object(core.Agent, "stream", side_effect=core.CutOff):
            with self.assertRaises(core.CutOff):
                await a.stream([], "auto", 0)
        self.assertEqual(a.local_call_timeouts, 0)

    async def test_output_check_distinguishes_registration_and_structure(self):
        a = harness.AxiomAgent(Session(), "full")
        a.set_deliverables([{"path": "/app/work.zip"}])
        self.assertFalse(a.output_status)
        a.turns = 12
        a.session.exec = AsyncMock(return_value={"exit_code": 0, "output": json.dumps([
            {"path": "/app/work.zip", "bytes": 112, "status": "fail"}])})
        await a.verify_deliverables()
        self.assertEqual(a.output_status, {"checked_turn":12, "nonempty_files":1, "structure_pass":0, "check_unknown":0})
        a.set_deliverables([{"path": "/app/new.zip"}])
        self.assertFalse(a.output_status)
        await a.verify_deliverables()
        self.assertEqual(a.output_status["check_unknown"], 1)

    async def test_delivery_warning_prompts_for_archive_before_deadline(self):
        a = harness.AxiomAgent(Session(), "full")
        a.delivery_first = True
        a.local_wall_limit = 550
        a.set_deliverables([{"path": "/app/work.zip"}])
        a.session.exec = AsyncMock(return_value={"exit_code": 0, "output": json.dumps([
            {"path": "/app/work.zip", "status": "fail"}])})
        async def complete(**kwargs):
            self.assertIn("Delivery deadline approaching", a.messages[-1]["content"])
            a.session.exec.return_value = {"exit_code": 0, "output": json.dumps([
                {"path": "/app/work.zip", "bytes": 130, "status": "pass"}])}
            return reply("Saved the archive.")
        a.complete = complete
        self.assertEqual(await a.run(), "Saved the archive.")
        self.assertEqual(a.output_status["structure_pass"], 1)

    async def test_expired_local_wall_window_never_calls_model(self):
        a = harness.AxiomAgent(Session(), "full")
        a.local_wall_limit = 1
        a.started_at -= 10
        with patch.object(core.Agent, "stream") as request:
            with self.assertRaises(core.OutOfTime):
                await a.stream([], "auto", 0)
            request.assert_not_called()

    async def test_exact_readonly_cycle_stops_after_two_recoveries(self):
        a = harness.AxiomAgent(Session(), "plan")
        a.cycle_guard = True
        async def read_file(path): return "synthetic unchanging input"
        a.read_file = read_file
        async def complete(**kwargs):
            return reply(calls=[("read_file", {"path": "example.txt"})], finish="tool_calls")
        async def finish(why): return "Incomplete synthetic result."
        a.complete, a.finish = complete, finish
        result = await a.run()
        self.assertIn("Work stopped after repeated", result)
        self.assertEqual(a.turns, 15)
        self.assertEqual(a.cycle_recoveries, 3)

    async def test_mutation_breaks_readonly_cycle(self):
        a = harness.AxiomAgent(Session(), "full")
        a.cycle_guard = True
        for _ in range(4):
            a._observe_cycle("inspect_source", "A")
        self.assertEqual(a.cycle_period, 0)
        a._observe_cycle("write_file", "edit")
        a._observe_cycle("inspect_source", "A")
        self.assertEqual(a.cycle_period, 0)
        for _ in range(4):
            a._observe_cycle("inspect_source", "A")
            a._observe_cycle("inspect_artifact", "B")
        self.assertEqual(a.cycle_period, 2)

    async def test_live_progress_omits_model_payload(self):
        a = harness.AxiomAgent(Session(), "full")
        a.live_progress = True
        synthetic = reply("secret synthetic output")
        synthetic.usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20)
        with patch.object(core.Agent, "stream", return_value=synthetic), patch("sys.stderr", new_callable=io.StringIO) as log:
            await a.stream([{"role":"user","content":"secret synthetic input"}], "auto", 0)
            events = [json.loads(line.removeprefix("AXIOM_PROGRESS ")) for line in log.getvalue().splitlines()]
            self.assertEqual([e["event"] for e in events], ["request_start", "request_end"])
            self.assertEqual(events[-1]["output_tokens"], 20)
            self.assertNotIn("secret synthetic", log.getvalue())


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
