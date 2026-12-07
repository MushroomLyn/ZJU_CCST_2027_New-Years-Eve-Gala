"""Lightweight SSE clients on the test host, without SSH multiplexing."""

import argparse
import asyncio
import json
import math
import time
from collections import Counter
from pathlib import Path


def percentile(values, p):
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, math.ceil(len(values) * p) - 1)], 1)


class Probe:
    def __init__(self, index):
        self.index = index
        self.opened = False
        self.events = 0
        self.frame_errors = 0
        self.sample_json_errors = 0
        self.phases = {}
        self.disconnected = False
        self.error = None
        self.writer = None
        self.reader_task = None
        self.closing = False

    async def connect(self, game):
        try:
            reader, self.writer = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", 18080), timeout=10
            )
            self.writer.write(
                b"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:18080\r\n"
                b"Accept: text/event-stream\r\nConnection: keep-alive\r\n\r\n"
            )
            await self.writer.drain()
            header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
            if b" 200 " not in header.split(b"\r\n", 1)[0]:
                raise RuntimeError(f"Unexpected SSE response: {header[:100]!r}")
            self.opened = True
            self.reader_task = asyncio.create_task(self.read(reader, game))
            return True
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            if self.writer:
                self.writer.close()
            return False

    async def read(self, reader, game):
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                if not line.startswith(b"data: "):
                    continue
                self.events += 1
                body = line[6:].rstrip(b"\r\n")
                if not body.startswith(b"{") or not body.endswith(b"}") or body.count(b'"mode"') != 1:
                    self.frame_errors += 1
                    continue
                if self.events % 32 == 0:
                    try:
                        json.loads(body)
                    except (ValueError, UnicodeDecodeError):
                        self.sample_json_errors += 1
                phase = None
                if b'"phase": "reveal"' in body and b'"question_index": 0' in body:
                    phase = "reveal:0"
                elif b'"phase": "question"' in body and b'"question_index": 1' in body:
                    phase = "question:1"
                elif b'"phase": "question"' in body and b'"question_index": 0' in body:
                    phase = "question:0"
                if phase and phase not in self.phases:
                    try:
                        value = json.loads(body)
                        if value.get("active_game") != game:
                            continue
                        current = value["game"]
                        started_at = current["reveal_started_at"] if phase.startswith("reveal") else current["question_started_at"]
                        self.phases[phase] = {
                            "received_at_ms": time.time() * 1000,
                            "started_at_ms": started_at,
                        }
                    except (ValueError, KeyError, TypeError):
                        self.frame_errors += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            if not self.closing:
                self.disconnected = True

    def close(self):
        self.closing = True
        if self.writer:
            self.writer.close()
        if self.reader_task:
            self.reader_task.cancel()


async def run(args):
    probes = [Probe(i) for i in range(1, args.users + 1)]
    print(f"Opening {args.users} direct SSE connections over {args.connect_seconds}s", flush=True)
    semaphore = asyncio.Semaphore(100)

    async def open_one(probe):
        await asyncio.sleep((probe.index - 1) * args.connect_seconds / args.users)
        async with semaphore:
            return await probe.connect(args.game)

    opened = await asyncio.gather(*(open_one(probe) for probe in probes))
    print(f"SSE opened: {sum(opened)}/{args.users}", flush=True)
    first_next = None
    deadline = time.monotonic() + args.max_wait_seconds
    while time.monotonic() < deadline:
        delivered = sum("question:1" in p.phases for p in probes)
        if delivered and first_next is None:
            first_next = time.monotonic()
            print(f"First next-question event received; {delivered}/{args.users} so far", flush=True)
        if first_next is not None:
            if delivered == sum(opened):
                await asyncio.sleep(2)
                break
            if time.monotonic() - first_next >= 15:
                break
        await asyncio.sleep(0.5)

    phases = {}
    for key in ("question:0", "reveal:0", "question:1"):
        observations = [p.phases[key] for p in probes if key in p.phases]
        lag = [value["received_at_ms"] - value["started_at_ms"] for value in observations]
        phases[key] = {
            "delivered": len(observations),
            "started_at_ms": observations[0]["started_at_ms"] if observations else None,
            "lag_p50_ms": percentile(lag, 0.5),
            "lag_p95_ms": percentile(lag, 0.95),
            "lag_max_ms": round(max(lag), 1) if lag else None,
            "delivery_spread_ms": round(max(value["received_at_ms"] for value in observations) - min(value["received_at_ms"] for value in observations), 1) if observations else None,
        }
    timing = {}
    if phases["question:0"]["started_at_ms"] and phases["question:1"]["started_at_ms"]:
        if args.game == 1 and phases["reveal:0"]["started_at_ms"]:
            timing["question_to_reveal_delay_ms"] = phases["reveal:0"]["started_at_ms"] - phases["question:0"]["started_at_ms"] - 30_000
            timing["reveal_to_next_delay_ms"] = phases["question:1"]["started_at_ms"] - phases["reveal:0"]["started_at_ms"] - 10_000
        else:
            timing["question_to_next_delay_ms"] = phases["question:1"]["started_at_ms"] - phases["question:0"]["started_at_ms"] - 30_000
    result = {
        "users": args.users,
        "game": args.game,
        "opened": sum(opened),
        "open_errors": dict(Counter(p.error for p in probes if not p.opened)),
        "disconnects": sum(p.disconnected for p in probes),
        "frame_errors": sum(p.frame_errors for p in probes),
        "sampled_json_errors": sum(p.sample_json_errors for p in probes),
        "total_events": sum(p.events for p in probes),
        "phases": phases,
        "timing": timing,
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"SSE report written: {args.output}; next question {phases['question:1']['delivered']}/{args.users}", flush=True)
    for probe in probes:
        probe.close()
    await asyncio.gather(*(p.reader_task for p in probes if p.reader_task), return_exceptions=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, required=True)
    parser.add_argument("--game", type=int, choices=(1, 2), default=1)
    parser.add_argument("--connect-seconds", type=float, default=20)
    parser.add_argument("--max-wait-seconds", type=float, default=130)
    parser.add_argument("--output", required=True)
    asyncio.run(run(parser.parse_args()))
