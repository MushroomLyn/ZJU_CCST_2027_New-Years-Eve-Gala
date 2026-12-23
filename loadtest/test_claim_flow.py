"""Exercise nickname participation, private claim tokens, ranking, and recovery."""

import hashlib
import importlib.util
import json
import os
import shutil
import tempfile
import threading
from http.server import ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen


APP = Path(__file__).resolve().parents[1] / "app.py"


def load_app(path):
    spec = importlib.util.spec_from_file_location("lottery_claim_flow_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"ADMIN_TOKEN": "test-admin", "PRESENCE_SECRET": "test-presence"}):
    root = Path(directory)
    shutil.copy2(APP, root / "app.py")
    (root / "static" / "assets").mkdir(parents=True)
    shutil.copy2(APP.parent / "static" / "assets" / "lottery-round1-v2-4k.webp", root / "static" / "assets")
    shutil.copy2(APP.parent / "static" / "screen.html", root / "static")
    (root / "data").mkdir()
    app = load_app(root / "app.py")
    # Small batches keep the existing identity and recovery scenarios concise.
    app.LOTTERY_BATCH_SIZES = (1, 1)
    app.persist()
    app.Handler.log_message = lambda self, fmt, *args: None
    server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def request(path, body=None, admin=False):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"}
        if admin:
            headers["X-Admin-Token"] = "test-admin"
        try:
            with urlopen(Request(base + path, data=data, headers=headers), timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)

    def checkin(scope):
        details = {"scope": scope} if scope.startswith("game") else {"round": int(scope[5:])}
        status, result = request("/api/presence/checkin", {**details, "presence_token": app.make_presence_token(scope)})
        assert status == 200, result
        return result["checkin_token"]

    def admin(path, body):
        if path == "/api/admin/draw":
            body = {"batch": app.state["rounds"]["1"]["batches_drawn"] + 1, "run_id": app.state["round_one_run_id"], **body}
        status, result = request(path, body, admin=True)
        assert status == 200, result
        if result.get("winners"):
            result["winner"] = result["winners"][0]
        return result

    try:
        with urlopen(base + "/assets/lottery-round1-v2-4k.webp") as image_response:
            assert image_response.headers["Content-Type"] == "image/webp"
            assert "max-age=86400" in image_response.headers["Cache-Control"]
            image_etag = image_response.headers["ETag"]
            assert image_response.read()
        try:
            urlopen(Request(base + "/assets/lottery-round1-v2-4k.webp", headers={"If-None-Match": image_etag}))
            raise AssertionError("Unchanged image should return 304")
        except HTTPError as unchanged:
            assert unchanged.code == 304 and not unchanged.read()
        for path in ("/screen", "/api/state"):
            with urlopen(base + path) as fresh_response:
                assert fresh_response.headers["Cache-Control"] == "no-store"
        status, screen_qr = request("/api/screen/presence?round=1", admin=True)
        assert status == 200 and 0 <= screen_qr["refresh_after"] <= app.PRESENCE_BUCKET_SECONDS
        assert abs(screen_qr["expires_in"] - screen_qr["refresh_after"] - app.PRESENCE_BUCKET_SECONDS) < .01
        assert screen_qr["path"].startswith("/join?round=1#presence=")
        first_checkin = checkin("round1")
        status, first = request("/api/submit", {"nickname": "同名", "text": "第一份祝福", "checkin_token": first_checkin})
        assert status == 200 and "claim_token" not in first, first
        status, second = request("/api/submit", {"nickname": "同名", "text": "第二份祝福", "checkin_token": checkin("round1")})
        assert status == 200 and "claim_token" not in second
        assert first["participation_token"] != second["participation_token"]
        first_token = app.lottery_participation[first["participation_token"]]
        second_token = app.lottery_participation[second["participation_token"]]
        status, repeat = request("/api/submit", {"nickname": "同名", "text": "再发一份", "checkin_token": first_checkin})
        assert status == 200 and repeat["participation_token"] == first["participation_token"] and "claim_token" not in repeat
        credentials = {"participation_token": first["participation_token"]}
        repeat_checkin = checkin("round1")
        status, repeat = request("/api/submit", {"nickname": "同名", "text": "重新扫码再发", "checkin_token": repeat_checkin, **credentials})
        assert status == 200 and repeat["participant_id"] == first["participant_id"] and "claim_token" not in repeat
        status, pending = request("/api/lottery/result", credentials)
        assert status == 200 and pending["status"] == "pending" and "claim_token" not in pending

        for index in range(15):
            status, result = request("/api/submit", {"nickname": f"观众{index}", "text": "祝福", "checkin_token": checkin("round1")})
            assert status == 200, result
        status, public = request("/api/state")
        assert status == 200 and len(public["messages"]) == 14
        assert len(app.state["claims"]) == 17
        assert "claims" not in public and first_token not in json.dumps(public, ensure_ascii=False)
        assert first["participation_token"] not in json.dumps(public, ensure_ascii=False)
        assert "student_id" not in public["messages"][-1]

        recovered = load_app(root / "app.py")
        assert first_token in recovered.state["claims"]
        assert recovered.lottery_participation[first["participation_token"]] == first_token
        assert len(recovered.state["messages"]) == 14
        checkin_hash = hashlib.sha256(repeat_checkin.encode("utf-8")).hexdigest()
        assert recovered.round_one_checkins[(first["run_id"], checkin_hash)] == first_token

        same_round = admin("/api/admin/round", {"round": 1, "action": "start"})["state"]
        assert same_round["round_one_run_id"] == first["run_id"]
        assert len(same_round["messages"]) == 14

        with patch.object(app.random, "sample", lambda items, count: items[:count]):
            draw = admin("/api/admin/draw", {})
        assert draw["winner"]["participant_id"] == first["participant_id"]
        assert "student_id" not in draw["winner"]
        expected_mask = first_token[:7] + "-***-" + first_token[-4:]
        assert draw["winner"]["masked_token"] == expected_mask
        assert first_token not in json.dumps(draw["state"], ensure_ascii=False)
        status, won = request("/api/lottery/result", credentials)
        assert status == 200 and won["status"] == "won" and won["claim_token"] == first_token
        assert won["prize_id"] == "toothbrush" and won["prize"] == "usmile电动牙刷"
        status, inaccessible = request("/api/lottery/result", {"participation_token": first["participant_id"]})
        assert status == 404 and "claim_token" not in inaccessible
        status, pending = request("/api/lottery/result", {"participation_token": second["participation_token"]})
        assert status == 200 and pending["status"] == "pending" and "claim_token" not in pending
        status, claim_status = request("/api/claim/status", {"claim_token": first_token})
        assert status == 200 and claim_status["claim"]["won"]
        status, loser = request("/api/claim/status", {"claim_token": second_token})
        assert status == 200 and not loser["claim"]["won"]
        status, denied = request("/api/admin/claim", {"claim_token": first_token, "action": "verify"})
        assert status == 401, denied
        verified = admin("/api/admin/claim", {"claim_token": first_token, "action": "verify"})
        assert verified["claim"]["won"] and not verified["claim"]["redeemed"]
        redeemed = admin("/api/admin/claim", {"claim_token": first_token, "action": "redeem"})
        assert redeemed["claim"]["redeemed"]
        assert admin("/api/admin/claim", {"claim_token": first_token, "action": "redeem"})["claim"]["redeemed"]
        status, cannot_redeem = request("/api/admin/claim", {"claim_token": second_token, "action": "redeem"}, admin=True)
        assert status == 409, cannot_redeem
        status, public = request("/api/state")
        assert first_token not in json.dumps(public, ensure_ascii=False)

        admin("/api/admin/round", {"round": 2, "action": "start"})
        status, missing_identity = request("/api/submit", {"nickname": "随便", "text": "愿望", "checkin_token": checkin("round2")})
        assert status == 400, missing_identity
        status, wrong_identity = request("/api/submit", {"name": "随便", "student_id": "000", "text": "愿望", "checkin_token": checkin("round2")})
        assert status == 403, wrong_identity
        status, accepted = request("/api/submit", {"name": "宇宙番茄", "student_id": "2027000001", "text": "愿望", "checkin_token": checkin("round2")})
        assert status == 200 and "claim_token" not in accepted, accepted
        status, old_winner = request("/api/claim/status", {"claim_token": first_token})
        assert status == 200 and old_winner["claim"]["won"] and old_winner["claim"]["redeemed"]

        admin("/api/admin/round", {"round": 3, "action": "start"})
        status, missing_identity = request("/api/submit", {"nickname": "随便", "checkin_token": checkin("round3")})
        assert status == 400, missing_identity
        status, gift = request("/api/submit", {"name": "宇宙番茄", "student_id": "2027000001", "checkin_token": checkin("round3")})
        assert status == 200 and "gift" in gift and "claim_token" not in gift, gift

        game_tokens = []
        lyric_questions = app.GAME_QUESTIONS["2"]
        assert len(lyric_questions) == 10
        assert all(len(question["options"]) == 4 and question["answer"] in "ABCD"
                   and "max_length" not in question for question in lyric_questions)
        for number, answer in ((1, "C"), (2, "D")):
            admin("/api/admin/game", {"game": number, "action": "lobby"})
            players = []
            for _ in range(2):
                status, joined = request("/api/game/join", {"game": number, "nickname": "同名", "checkin_token": checkin(f"game{number}")})
                assert status == 200, joined
                players.append(joined)
            assert players[0]["player_id"] != players[1]["player_id"]
            started = admin("/api/admin/game", {"game": number, "action": "start"})["state"]["game"]
            assert started["question"]["duration"] == 15 and "reveal_duration" not in started
            assert started["join_open"]
            status, late_player = request("/api/game/join", {
                "game": number, "nickname": "中途加入", "checkin_token": checkin(f"game{number}"),
            })
            assert status == 200 and late_player["game"]["phase"] == "question"
            assert "answer" not in late_player["game"]["question"]
            next_action = {"game": number, "action": "next", "run_id": started["run_id"], "question_index": 0}
            status, _ = request("/api/admin/game", next_action, admin=True)
            assert status == 409
            payload = {"game": number, "player_id": players[0]["player_id"], "player_token": players[0]["player_token"],
                       "question_index": 0, "answer": answer}
            if number == 2:
                status, question_state = request("/api/state")
                assert status == 200 and len(question_state["game"]["question"]["options"]) == 4
                assert "answer" not in question_state["game"]["question"]
                status, invalid_choice = request("/api/game/answer", {**payload, "answer": "无曰已是无曰遂真"})
                assert status == 400, invalid_choice
            status, submitted = request("/api/game/answer", payload)
            assert status == 200 and "claim_token" not in submitted, submitted
            game_token = app.state["games"][str(number)]["participants"][players[0]["player_id"]]["claim_token"]
            assert game_token not in game_tokens
            winner_credentials = {key: payload[key] for key in ("game", "player_id", "player_token")}
            if number == 1:
                quiz_player = winner_credentials
            loser_credentials = {"game": number, "player_id": players[1]["player_id"], "player_token": players[1]["player_token"]}
            status, other_answer = request("/api/game/answer", {
                **payload, **loser_credentials, "answer": "B" if answer != "B" else "A",
            })
            assert status == 200 and "claim_token" not in other_answer
            assert app.state["games"][str(number)]["answers"][players[0]["player_id"]]["0"]["correct"]
            if number == 2:
                with app.state_lock:
                    app.state["games"]["2"]["phase"] = "reveal"
                    revealed = app.public_state()["game"]["question"]
                    app.state["games"]["2"]["phase"] = "question"
                assert revealed["answer"] == "D" and revealed["options"][3] == "无曰已是 无曰遂真"
            game_tokens.append(game_token)
            replayed_game = load_app(root / "app.py")
            assert replayed_game.state["claims"][game_token]["participant_id"] == players[0]["player_id"]
            assert replayed_game.state["games"][str(number)]["participants"][players[0]["player_id"]]["claim_token"] == game_token
            status, duplicate = request("/api/game/answer", payload)
            assert status == 200 and duplicate["already_submitted"] and "claim_token" not in duplicate
            status, recovered_claim = request("/api/game/claim", {**payload, "answer": None})
            assert status == 200 and recovered_claim["submitted"] and recovered_claim["status"] == "pending"
            assert "claim_token" not in recovered_claim
            status, wrong_player = request("/api/game/claim", {"game": number, "player_id": players[1]["player_id"],
                                                            "player_token": players[0]["player_token"]})
            assert status == 403, wrong_player
            status, public = request("/api/state")
            assert game_token not in json.dumps(public, ensure_ascii=False)
            with app.state_lock:
                game = app.state["games"][str(number)]
                game["phase"] = "reveal"
            status, revealed_join = request("/api/game/join", {
                "game": number, "nickname": "答案公布时加入", "checkin_token": checkin(f"game{number}"),
            })
            assert status == 200 and revealed_join["game"]["question"]["answer"] == answer
            next_game = admin("/api/admin/game", next_action)["state"]["game"]
            assert next_game["phase"] == "question" and next_game["question_index"] == 1
            assert next_game["join_open"] and next_game["question"]["duration"] == 15
            ticket = checkin(f"game{number}")
            with app.state_lock:
                game["phase"] = "reveal"
                game["question_index"] = next_game["question_count"] - 1
            status, final_answer = request("/api/state")
            assert status == 200 and not final_answer["game"]["join_open"]
            status, _ = request("/api/game/join", {
                "game": number, "nickname": "最后一题后加入", "checkin_token": ticket,
            })
            assert status == 409
            status, _ = request("/api/presence/checkin", {
                "scope": f"game{number}", "presence_token": app.make_presence_token(f"game{number}"),
            })
            assert status == 409
            rank = app.rank_game_participants
            with patch.object(app, "rank_game_participants", lambda *args: rank(*args)[:1]):
                result = admin("/api/admin/game", {"game": number, "action": "results"})
            winners = result["state"]["game"]["winners"]
            assert len(winners) == 1 and winners[0]["player_id"] == players[0]["player_id"]
            assert "student_id" not in winners[0] and game_token not in json.dumps(result["state"])
            status, won = request("/api/game/claim", winner_credentials)
            assert status == 200 and won["status"] == "won" and won["claim_token"] == game_token
            status, lost = request("/api/game/claim", loser_credentials)
            assert status == 200 and lost["status"] == "lost" and "claim_token" not in lost
            status, personal = request("/api/claim/status", {"claim_token": game_token})
            assert status == 200 and personal["claim"]["won"]

        assert len(set(game_tokens + [first_token, second_token])) == 4
        status, won = request("/api/game/claim", quiz_player)
        assert status == 200 and won["status"] == "won" and won["claim_token"] == game_tokens[0]
        status, earlier_game = request("/api/claim/status", {"claim_token": game_tokens[0]})
        assert status == 200 and earlier_game["claim"]["won"]
        restored = load_app(root / "app.py")
        assert restored.state["claims"][game_tokens[-1]]["won"]
        assert restored.state["claims"][first_token]["redeemed"]
        saved = json.loads((root / "data" / "state.json").read_text(encoding="utf-8"))
        saved["winners"][0].pop("masked_token")
        saved["winners"][0].pop("run_id", None)
        saved["claims"][first_token].pop("prize_id")
        (root / "data" / "state.json").write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        restored_legacy = load_app(root / "app.py")
        assert restored_legacy.public_state()["winners"][0]["masked_token"] == expected_mask
        assert restored_legacy.state["claims"][first_token]["prize_id"] == "toothbrush"

        def lottery(action):
            return admin("/api/admin/round", {"round": 1, "action": action})["state"]

        # Starting a new draw after the games must not inherit the previous draw.
        new_run = lottery("start")
        assert new_run["round_one_run_id"] != first["run_id"]
        status, closed = request("/api/lottery/result", {"participation_token": second["participation_token"]})
        assert status == 200 and closed["status"] == "closed" and "claim_token" not in closed
        paused = lottery("pause")
        assert paused["winners"] == [] and paused["rounds"]["1"]["drawn"] == 0
        assert not paused["rounds"]["1"]["show_results"]
        assert admin("/api/admin/claim", {"claim_token": first_token, "action": "verify"})["claim"]["redeemed"]
        lottery("resume")
        status, fresh = request("/api/submit", {"nickname": "同名", "text": "新场次", "checkin_token": checkin("round1")})
        assert status == 200
        paused = lottery("pause")
        assert paused["messages"] and not paused["winners"]
        drawn = admin("/api/admin/draw", {})["state"]
        assert drawn["rounds"]["1"]["show_results"] and drawn["rounds"]["1"]["drawn"] == 1
        assert [w["participant_id"] for w in drawn["winners"]] == [fresh["participant_id"]]
        lottery("resume")
        paused = lottery("pause")
        assert not paused["rounds"]["1"]["show_results"] and paused["winners"] == drawn["winners"]

        # Reproduce a pre-fix snapshot with mixed runs and an exhausted quota.
        mixed = json.loads(app.STATE_FILE.read_text(encoding="utf-8"))
        mixed["winners"].extend(saved["winners"])
        mixed["rounds"]["1"]["drawn"] = 3
        app.STATE_FILE.write_text(json.dumps(mixed), encoding="utf-8")
        restored = load_app(root / "app.py").public_state()
        assert restored["winners"] == drawn["winners"] and restored["rounds"]["1"]["drawn"] == 1
        assert not restored["rounds"]["1"]["show_results"]

        admin("/api/admin/reset", {})
        lottery("start")
        lottery("pause")
        reset = load_app(root / "app.py")
        assert not reset.state["claims"] and not reset.state["messages"] and not reset.state["winners"]
        assert reset.state["rounds"]["1"]["drawn"] == 0 and not reset.state["rounds"]["1"]["show_results"]

        app.LOTTERY_BATCH_SIZES = (30, 20)
        admin("/api/admin/reset", {})
        lottery("start")
        run_id = app.state["round_one_run_id"]
        first_body = {"batch": 1, "run_id": run_id}
        status, insufficient = request("/api/admin/draw", first_body, admin=True)
        assert status == 409 and app.state["rounds"]["1"]["batches_drawn"] == 0
        assert app.state["collecting"]
        for index in range(55):
            status, result = request("/api/submit", {"nickname": "重复昵称", "text": "祝福", "checkin_token": checkin("round1")})
            assert status == 200
        saved_checkin = checkin("round1")
        with patch.object(app, "persist", side_effect=OSError("disk failure")):
            status, failure = request("/api/admin/draw", first_body, admin=True)
        assert status == 503 and not app.state["winners"]
        assert not any(c["won"] for c in app.state["claims"].values())
        with ThreadPoolExecutor(max_workers=2) as pool:
            concurrent = list(pool.map(lambda _: request("/api/admin/draw", first_body, admin=True), range(2)))
        assert sorted(status for status, _ in concurrent) == [200, 409]
        first_batch = next(result for status, result in concurrent if status == 200)
        assert len(first_batch["winners"]) == 30
        assert first_batch["state"]["rounds"]["1"]["drawn"] == 30
        status, stale = request("/api/admin/draw", first_body, admin=True)
        assert status == 409 and app.state["rounds"]["1"]["drawn"] == 30
        recovered = load_app(root / "app.py")
        assert recovered.state["rounds"]["1"]["batches_drawn"] == 1
        assert recovered.state["rounds"]["1"]["max_winners"] == 50
        # Reopen the same pool for batch 2, starting with the previous 12 messages.
        before_reopen = json.loads(json.dumps(app.state))
        reopen_body = {"round": 1, "action": "reopen", "run_id": run_id, "batch": 1}
        assert request("/api/admin/round", {**reopen_body, "run_id": "stale"}, admin=True)[0] == 409
        assert request("/api/admin/round", {**reopen_body, "batch": 2}, admin=True)[0] == 409
        assert app.state == before_reopen
        with patch.object(app, "persist", side_effect=OSError("disk failure")):
            assert request("/api/admin/round", reopen_body, admin=True)[0] == 503
        assert app.state == before_reopen
        reopened = admin("/api/admin/round", reopen_body)["state"]
        assert reopened["collecting"] and not reopened["rounds"]["1"]["replay_blessings"]
        assert not reopened["rounds"]["1"]["show_results"] and reopened["rounds"]["1"]["batches_drawn"] == 1
        assert not reopened["rounds"]["1"]["draw_complete"] and reopened["rounds"]["1"]["message_limit"] == 12
        assert reopened["round_one_run_id"] == run_id and reopened["winners"] == first_batch["state"]["winners"]
        assert app.state["claims"] == before_reopen["claims"]
        assert reopened["messages"] == before_reopen["messages"][-12:]
        winner_claim = next(c for c in app.state["claims"].values() if c["won"])
        waiting_claim = next(c for c in app.state["claims"].values() if not c["won"])
        old_waiting = {c["participant_id"] for c in app.state["claims"].values() if not c["won"]}
        for claim in [winner_claim, waiting_claim]:
            status, resent = request("/api/submit", {"nickname": "继续祝福", "text": "第二批也祝大家新年快乐", "checkin_token": saved_checkin, "participation_token": claim["participation_token"]})
            assert status == 200 and resent["participant_id"] == claim["participant_id"]
            assert len(app.state["claims"]) == 55
        assert app.state["claims"][winner_claim["token"]]["won"]
        assert request("/api/lottery/result", {"participation_token": winner_claim["participation_token"]})[1]["status"] == "won"
        newcomers = set()
        for index in range(20):
            status, result = request("/api/submit", {"nickname": "新增观众", "text": f"第二批新增祝福{index}", "checkin_token": checkin("round1")})
            assert status == 200
            newcomers.add(result["participant_id"])
            assert len(app.state["messages"]) == 12
        assert len(app.state["claims"]) == 75 and len(newcomers) == 20
        recovered = load_app(root / "app.py")
        assert recovered.state["messages"] == app.state["messages"]
        assert recovered.state["claims"] == app.state["claims"]
        assert recovered.state["rounds"]["1"]["message_limit"] == 12 and recovered.state["collecting"]
        repeated = admin("/api/admin/round", {**reopen_body, "action": "replay"})["state"]
        assert repeated["winners"] == reopened["winners"] and repeated["round_one_run_id"] == run_id
        assert repeated["collecting"] and len(app.state["claims"]) == 75
        # Select from both old non-winners and newcomers to prove the union pool.
        with patch.object(app.random, "sample", lambda items, count: items[-10:] + items[:count - 10]):
            second_batch = admin("/api/admin/draw", {"batch": 2, "run_id": run_id})
        assert len(second_batch["winners"]) == 20
        second_ids = {winner["participant_id"] for winner in second_batch["winners"]}
        assert len(second_ids & old_waiting) == 10 and len(second_ids & newcomers) == 10
        assert second_batch["state"]["rounds"]["1"]["show_results"] and not second_batch["state"]["collecting"]
        assert not second_batch["state"]["rounds"]["1"]["replay_blessings"]
        assert request("/api/admin/round", reopen_body, admin=True)[0] == 409
        assert request("/api/admin/round", {**reopen_body, "batch": 2}, admin=True)[0] == 409
        prizes = {claim["participant_id"]: claim["prize_id"] for claim in app.state["claims"].values() if claim["won"]}
        assert [prizes[w["participant_id"]] for w in first_batch["winners"]] == ["toothbrush"] * 15 + ["dryer"] * 15
        assert [prizes[w["participant_id"]] for w in second_batch["winners"]] == ["speaker"] * 20
        assert len({w["participant_id"] for w in first_batch["winners"] + second_batch["winners"]}) == 50
        assert all(c["won"] for c in app.state["claims"].values() if c.get("participant_id") in
                   {w["participant_id"] for w in second_batch["winners"]})
        assert second_batch["state"]["rounds"]["1"]["drawn"] == 50
        losing_participant = next(claim for claim in app.state["claims"].values() if not claim["won"])
        status, lost = request("/api/lottery/result", {"participation_token": losing_participant["participation_token"]})
        assert status == 200 and lost["status"] == "lost" and "claim_token" not in lost
        status, exhausted = request("/api/admin/draw", {"batch": 3, "run_id": run_id}, admin=True)
        assert status == 409 and len(app.state["winners"]) == 50
        assert load_app(root / "app.py").state["rounds"]["1"]["batches_drawn"] == 2
        lottery("start")
        assert not app.state["winners"] and app.state["rounds"]["1"]["batches_drawn"] == 0

        # A small first pool can still reopen for newcomers without re-awarding anyone.
        for index in range(3):
            assert request("/api/submit", {"nickname": "第一批小奖池", "text": "祝福", "checkin_token": checkin("round1")})[0] == 200
        small_first = admin("/api/admin/draw", {})["state"]
        assert small_first["rounds"]["1"]["draw_complete"] and small_first["rounds"]["1"]["batches_drawn"] == 2
        small_reopened = admin("/api/admin/round", {"round": 1, "action": "reopen", "run_id": small_first["round_one_run_id"], "batch": 2})["state"]
        assert small_reopened["collecting"] and small_reopened["rounds"]["1"]["batches_drawn"] == 1
        assert not small_reopened["rounds"]["1"]["draw_complete"]
        for index in range(2):
            assert request("/api/submit", {"nickname": "后来扫码", "text": "新祝福", "checkin_token": checkin("round1")})[0] == 200
        small_second = admin("/api/admin/draw", {})
        assert len(small_second["winners"]) == 2 and all(w["name"] == "后来扫码" for w in small_second["winners"])
        assert len({w["participant_id"] for w in small_second["state"]["winners"]}) == 5
    finally:
        server.shutdown()
        server.server_close()

print("Nickname, claim token, draw, game ranking, redemption, and restart checks passed")
