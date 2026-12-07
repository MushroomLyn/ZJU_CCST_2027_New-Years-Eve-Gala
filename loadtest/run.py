"""Exercise the isolated game server with persistent SSE clients and burst answers."""

import argparse
import asyncio
import json
import math
import statistics
import time
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import aiohttp

SSE_BASES = [f"http://127.0.0.1:{port}" for port in range(18080, 18084)]
REQUEST_BASES = [f"http://127.0.0.1:{port}" for port in range(18084, 18086)]
ADMIN = "loadtest-admin-only"


def percentile(values, p):
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, math.ceil(p * len(values)) - 1)], 1)


def latency_summary(values):
    return {
        "count": len(values),
        "p50_ms": percentile(values, 0.5),
        "p95_ms": percentile(values, 0.95),
        "p99_ms": percentile(values, 0.99),
        "max_ms": round(max(values), 1) if values else None,
    }


async def server_presence_token(session, game):
    async with asyncio.timeout(10):
        async with session.get(
            REQUEST_BASES[0] + f"/api/screen/presence?scope=game{game}",
            headers={"X-Admin-Token": ADMIN},
        ) as response:
            data = await response.json(content_type=None)
            if response.status != 200:
                raise RuntimeError(f"Screen token request failed: {response.status} {data}")
            return parse_qs(urlsplit(data["path"]).fragment)["presence"][0]


async def post_json(session, path, body, headers=None, timeout=30, base=REQUEST_BASES[0]):
    started = time.perf_counter()
    try:
        async with asyncio.timeout(timeout):
            async with session.post(base + path, json=body, headers=headers) as response:
                data = await response.json(content_type=None)
                return response.status, data, (time.perf_counter() - started) * 1000
    except Exception as exc:
        return 0, {"error": f"{type(exc).__name__}: {exc}"}, (time.perf_counter() - started) * 1000


async def get_json(session, path, timeout=5, base=REQUEST_BASES[0]):
    try:
        async with asyncio.timeout(timeout):
            async with session.get(base + path) as response:
                return await response.json(content_type=None) if response.status == 200 else None
    except Exception:
        return None


class SSEProbe:
    def __init__(self, index):
        self.index = index
        self.response = None
        self.task = None
        self.events = 0
        self.json_errors = 0
        self.disconnected = False
        self.closing = False
        self.error = None
        self.phases = {}

    async def connect(self, session, game):
        try:
            base = SSE_BASES[(self.index - 1) % len(SSE_BASES)]
            self.response = await asyncio.wait_for(session.get(base + "/api/events"), timeout=12)
            if self.response.status != 200:
                self.error = f"HTTP {self.response.status}"
                self.response.close()
                return False
            self.task = asyncio.create_task(self.read(game))
            return True
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            return False

    async def read(self, game):
        try:
            async for line in self.response.content:
                if not line.startswith(b"data: "):
                    continue
                self.events += 1
                try:
                    payload = json.loads(line[6:])
                    if payload.get("mode") != "game" or payload.get("active_game") != game:
                        continue
                    current = payload["game"]
                    key = f"{current['phase']}:{current['question_index']}"
                    if key not in self.phases:
                        self.phases[key] = {
                            "received_at_ms": time.time() * 1000,
                            "question_started_at": current.get("question_started_at"),
                            "reveal_started_at": current.get("reveal_started_at"),
                        }
                except (ValueError, KeyError, TypeError):
                    self.json_errors += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            if not self.closing:
                self.disconnected = True

    def close(self):
        self.closing = True
        if self.response:
            self.response.close()
        if self.task:
            self.task.cancel()


async def run(args):
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=None)
    connector = aiohttp.TCPConnector(limit=0, limit_per_host=0)
    probes = [] if args.no_sse else [SSEProbe(i) for i in range(1, args.users + 1)]
    result = {"users": args.users, "game": args.game, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        status, data, ms = await post_json(
            session, "/api/admin/game", {"game": args.game, "action": "lobby"},
            headers={"X-Admin-Token": ADMIN}, timeout=20,
        )
        if status != 200:
            raise RuntimeError(f"Could not create isolated lobby: {status} {data}")
        print(f"Lobby ready; SSE source: {'server-side sink' if args.no_sse else 'local tunnel'}", flush=True)

        open_semaphore = asyncio.Semaphore(80)

        async def open_one(probe):
            await asyncio.sleep((probe.index - 1) * args.connect_seconds / args.users)
            async with open_semaphore:
                return await probe.connect(session, args.game)

        opened = await asyncio.gather(*(open_one(probe) for probe in probes))
        result["sse_opened"] = sum(opened)
        result["sse_open_errors"] = dict(Counter(p.error for p in probes if p.error))
        if not args.no_sse:
            print(f"SSE opened: {result['sse_opened']}/{args.users}", flush=True)

        qr_token = await server_presence_token(session, args.game)
        qr_token_at = time.monotonic()
        qr_token_lock = asyncio.Lock()

        async def current_qr_token():
            nonlocal qr_token, qr_token_at
            if time.monotonic() - qr_token_at < 10:
                return qr_token
            async with qr_token_lock:
                if time.monotonic() - qr_token_at >= 10:
                    qr_token = await server_presence_token(session, args.game)
                    qr_token_at = time.monotonic()
            return qr_token

        joined = {}
        join_latencies = []
        checkin_latencies = []
        join_errors = Counter()
        join_semaphore = asyncio.Semaphore(160)

        async def join_one(index):
            await asyncio.sleep((index - 1) * args.join_seconds / args.users)
            async with join_semaphore:
                presence = await current_qr_token()
                status, data, ms = await post_json(
                    session, "/api/presence/checkin",
                    {"scope": f"game{args.game}", "presence_token": presence},
                    timeout=20, base=REQUEST_BASES[(index - 1) % len(REQUEST_BASES)],
                )
                checkin_latencies.append(ms)
                if status != 200:
                    join_errors[f"checkin {status}: {data.get('error', '')[:70]}"] += 1
                    return
                status, data, ms = await post_json(
                    session, "/api/game/join",
                    {"game": args.game, "nickname": f"LoadTest{index:04d}",
                     "checkin_token": data["checkin_token"]},
                    timeout=40, base=REQUEST_BASES[(index - 1) % len(REQUEST_BASES)],
                )
                join_latencies.append(ms)
                if status == 200:
                    joined[index] = (data["player_id"], data["player_token"])
                else:
                    join_errors[f"join {status}: {data.get('error', '')[:70]}"] += 1

        await asyncio.gather(*(join_one(index) for index in range(1, args.users + 1)))
        result["checkin_latency"] = latency_summary(checkin_latencies)
        result["join_latency"] = latency_summary(join_latencies)
        result["joined"] = len(joined)
        result["join_errors"] = dict(join_errors)
        print(f"Joined: {len(joined)}/{args.users}; join p95={result['join_latency']['p95_ms']} ms", flush=True)

        status, data, start_ms = await post_json(
            session, "/api/admin/game", {"game": args.game, "action": "start"},
            headers={"X-Admin-Token": ADMIN}, timeout=40,
        )
        result["start_response_ms"] = round(start_ms, 1)
        if status != 200:
            raise RuntimeError(f"Could not start question: {status} {data}")
        start_epoch_ms = data["state"]["game"]["question_started_at"]
        print(f"Question started; submitting {len(joined)} answers within {args.answer_seconds}s", flush=True)

        answer_latencies = []
        answer_errors = Counter()
        answer_success = 0
        claim_tokens = []
        answer_semaphore = asyncio.Semaphore(400)
        answer_items = sorted(joined.items())
        correct_answer = "C" if args.game == 1 else "无曰已是无曰遂真"

        async def answer_one(position, index, credentials):
            nonlocal answer_success
            await asyncio.sleep(position * args.answer_seconds / max(1, len(answer_items)))
            async with answer_semaphore:
                status, data, ms = await post_json(
                    session, "/api/game/answer",
                    {"game": args.game, "player_id": credentials[0],
                     "player_token": credentials[1], "question_index": 0,
                     "answer": correct_answer},
                    timeout=35, base=REQUEST_BASES[(index - 1) % len(REQUEST_BASES)],
                )
                answer_latencies.append(ms)
                if status == 200:
                    answer_success += 1
                    if data.get("claim_token"):
                        claim_tokens.append(data["claim_token"])
                else:
                    answer_errors[f"{status}: {data.get('error', '')[:70]}"] += 1

        await asyncio.gather(*(answer_one(pos, index, token) for pos, (index, token) in enumerate(answer_items)))
        result["answer_success"] = answer_success
        result["answer_attempted"] = len(answer_items)
        result["answer_latency"] = latency_summary(answer_latencies)
        result["answer_errors"] = dict(answer_errors)
        result["claim_tokens_issued"] = len(claim_tokens)
        result["claim_token_duplicates"] = len(claim_tokens) - len(set(claim_tokens))
        print(f"Answers: {answer_success}/{len(answer_items)}; answer p95={result['answer_latency']['p95_ms']} ms", flush=True)

        next_state = None
        deadline = time.monotonic() + 55
        while time.monotonic() < deadline:
            current = await get_json(session, "/api/state", timeout=5)
            if current and current.get("game", {}).get("question_index", -1) >= 1:
                next_state = current
                break
            await asyncio.sleep(0.5)
        if next_state:
            next_game = next_state["game"]
            result["next_question_index"] = next_game["question_index"]
            expected_ms = start_epoch_ms + 30_000 + (10_000 if args.game == 1 else 0)
            result["auto_next_delay_ms"] = next_game["question_started_at"] - expected_ms
            print(f"Next question observed; scheduler delay={result['auto_next_delay_ms']} ms", flush=True)
        else:
            result["next_question_index"] = None
            result["auto_next_delay_ms"] = None
            print("Next question not observed within 55s", flush=True)

        if args.no_sse:
            result["sse_mode"] = "external_server_side_sink"
        else:
            delivery_deadline = time.monotonic() + 15
            while time.monotonic() < delivery_deadline:
                if sum("question:1" in p.phases for p in probes) >= result["sse_opened"]:
                    break
                await asyncio.sleep(0.5)
            target = "question:1"
            deliveries = [p.phases[target]["received_at_ms"] for p in probes if target in p.phases]
            result["sse_next_question_delivered"] = len(deliveries)
            result["sse_delivery_spread_ms"] = round(max(deliveries) - min(deliveries), 1) if deliveries else None
            result["sse_reveal_delivered"] = sum("reveal:0" in p.phases for p in probes)
            result["sse_json_errors"] = sum(p.json_errors for p in probes)
            result["sse_disconnects"] = sum(p.disconnected for p in probes)
            result["sse_total_events"] = sum(p.events for p in probes)
            result["sse_clients_with_events"] = sum(p.events > 0 for p in probes)
            result["sse_by_tunnel"] = [
                {
                    "port": 18080 + tunnel,
                    "opened": sum(p.response is not None and p.response.status == 200 for p in probes if (p.index - 1) % len(SSE_BASES) == tunnel),
                    "next_question_delivered": sum(target in p.phases for p in probes if (p.index - 1) % len(SSE_BASES) == tunnel),
                    "events": sum(p.events for p in probes if (p.index - 1) % len(SSE_BASES) == tunnel),
                    "disconnects": sum(p.disconnected for p in probes if (p.index - 1) % len(SSE_BASES) == tunnel),
                }
                for tunnel in range(len(SSE_BASES))
            ]
        result["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        if not args.no_sse:
            print(
                f"SSE next-question {len(deliveries)}/{args.users}, "
                f"disconnects={result['sse_disconnects']}, JSON errors={result['sse_json_errors']}",
                flush=True,
            )
        for probe in probes:
            probe.close()
        await asyncio.gather(*(p.task for p in probes if p.task), return_exceptions=True)

    output = Path(args.output)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report: {output}", flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, required=True)
    parser.add_argument("--game", type=int, choices=(1, 2), default=1)
    parser.add_argument("--connect-seconds", type=float, default=20)
    parser.add_argument("--join-seconds", type=float, default=20)
    parser.add_argument("--answer-seconds", type=float, default=5)
    parser.add_argument("--no-sse", action="store_true")
    parser.add_argument("--output", required=True)
    asyncio.run(run(parser.parse_args()))
