"""Load-test nickname blessings and unique claim tokens on an isolated server."""

import argparse
import asyncio
import json
import time
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import aiohttp

from run import ADMIN, REQUEST_BASES, get_json, latency_summary, post_json


async def run(args):
    result = {"users": args.users, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    connector = aiohttp.TCPConnector(limit=0, limit_per_host=0)
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=None)
    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
        status, data, _ = await post_json(session, "/api/admin/round", {"round": 1, "action": "start"},
                                          headers={"X-Admin-Token": ADMIN})
        if status != 200:
            raise RuntimeError(f"Could not start round 1: {status} {data}")
        async with session.get(REQUEST_BASES[0] + "/api/screen/presence?round=1",
                               headers={"X-Admin-Token": ADMIN}) as response:
            qr = await response.json()
            if response.status != 200:
                raise RuntimeError(f"Could not obtain test QR: {response.status} {qr}")
            presence = parse_qs(urlsplit(qr["path"]).fragment)["presence"][0]

        checkin_latencies = []
        submit_latencies = []
        errors = Counter()
        issued = {}
        semaphore = asyncio.Semaphore(400)

        async def submit_one(index):
            await asyncio.sleep((index - 1) * args.submit_seconds / args.users)
            async with semaphore:
                base = REQUEST_BASES[(index - 1) % len(REQUEST_BASES)]
                status, data, ms = await post_json(session, "/api/presence/checkin",
                                                   {"round": 1, "presence_token": presence}, timeout=25, base=base)
                checkin_latencies.append(ms)
                if status != 200:
                    errors[f"checkin {status}: {data.get('error', '')[:60]}"] += 1
                    return
                status, data, ms = await post_json(session, "/api/submit",
                                                   {"nickname": f"观众{index % 50:02d}", "text": f"新年快乐 {index}",
                                                    "checkin_token": data["checkin_token"]}, timeout=35, base=base)
                submit_latencies.append(ms)
                if status == 200:
                    issued[data["participant_id"]] = data["claim_token"]
                else:
                    errors[f"submit {status}: {data.get('error', '')[:60]}"] += 1

        await asyncio.gather(*(submit_one(index) for index in range(1, args.users + 1)))
        result["checkin_latency"] = latency_summary(checkin_latencies)
        result["submit_latency"] = latency_summary(submit_latencies)
        result["submit_success"] = len(issued)
        result["unique_claim_tokens"] = len(set(issued.values()))
        result["errors"] = dict(errors)
        print(f"Blessings: {len(issued)}/{args.users}; p95={result['submit_latency']['p95_ms']} ms", flush=True)

        public = await get_json(session, "/api/state")
        result["visible_messages"] = len(public["messages"]) if public else None
        public_text = json.dumps(public, ensure_ascii=False) if public else ""
        result["public_token_leaks"] = sum(token in public_text for token in issued.values())

        status, data, draw_ms = await post_json(session, "/api/admin/draw", {},
                                                headers={"X-Admin-Token": ADMIN}, timeout=40)
        result["draw_response_ms"] = round(draw_ms, 1)
        result["draw_success"] = status == 200 and data.get("winner", {}).get("participant_id") in issued
        if result["draw_success"]:
            winner_token = issued[data["winner"]["participant_id"]]
            status, personal, _ = await post_json(session, "/api/claim/status", {"claim_token": winner_token})
            result["winner_token_verified"] = status == 200 and personal["claim"]["won"]
        else:
            result["draw_error"] = {"status": status, "data": data}

    result["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report: {args.output}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, required=True)
    parser.add_argument("--submit-seconds", type=float, default=5)
    parser.add_argument("--output", required=True)
    asyncio.run(run(parser.parse_args()))
