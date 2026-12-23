#!/usr/bin/env python3
import json
import hashlib
import hmac
import os
import random
import secrets
import threading
import time
import traceback
import uuid
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATA_DIR = ROOT / "data"
ROSTER_FILE = DATA_DIR / "roster.json"
STATE_FILE = DATA_DIR / "state.json"
GAME_JOURNAL_FILE = DATA_DIR / "game-events.jsonl"
GIFTS_FILE = DATA_DIR / "gifts.json"
PORT = int(os.environ.get("PORT", "80"))
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "change-me")
SCREEN_TOKEN = os.environ.get("SCREEN_TOKEN", "")
PRESENCE_SECRET = os.environ.get("PRESENCE_SECRET", ADMIN_TOKEN)
MAX_VISIBLE_MESSAGES = 14
PRESENCE_BUCKET_SECONDS = 30
CHECKIN_TTL_SECONDS = 600
GAME_QUESTION_SECONDS = 15
LOTTERY_BATCH_PRIZES = (
    ("toothbrush",) * 15 + ("dryer",) * 15,
    ("speaker",) * 20,
)
LOTTERY_BATCH_SIZES = tuple(len(batch) for batch in LOTTERY_BATCH_PRIZES)
LOTTERY_PRIZES = {
    "toothbrush": "usmile电动牙刷",
    "dryer": "徕芬吹风机",
    "speaker": "猫王音箱",
}


def read_json(path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return fallback


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


default_roster = [
    {"name": "宇宙番茄", "student_id": "2027000001"},
    {"name": "示例同学", "student_id": "2027000002"},
]
roster = read_json(ROSTER_FILE, default_roster)

default_gifts = [
    {
        "name": "好运糖葫芦",
        "description": "一串看起来平平无奇的糖葫芦，但是说不定会有什么特殊效果...",
    },
    {
        "name": "心想事成便利贴",
        "description": "看似普通的便利贴，把愿望写在上面，说不定能成真呢？",
    },
    {
        "name": "一个拥有无限token的chatGPT账号",
        "description": "天呐！妈妈再也不用担心我的ddl了！",
    },
    {
        "name": "开心果酱",
        "description": "“开心果 酱”，还是“开心 果酱”？无论是哪个都很好吧！",
    },
    {
        "name": "超能力小羊棉花糖",
        "description": "吃了以后可以随机获取一种超能力！",
    },
]
gifts = read_json(GIFTS_FILE, default_gifts)


GAME_QUESTIONS = {
    "1": [
        {"prompt": "图片里的这栋楼的名称是什么？", "image": "/assets/game-building-east.jpeg", "options": ["曹光彪主楼", "曹光彪西楼", "曹光彪东楼", "邵逸夫工商楼"], "answer": "C"},
        {"prompt": "图片里的这栋建筑叫什么？", "image": "/assets/game-crescent-building.jpeg", "options": ["曹光彪楼", "蟹老板", "小剧场", "月牙楼"], "answer": "D"},
        {"prompt": "看 emoji 猜成语：🛁🎈🐑🐑", "answer": "喜气洋洋", "max_length": 4},
        {"prompt": "看 emoji 猜成语：♨️♨️🌞⬆️", "answer": "蒸蒸日上", "max_length": 4},
        {"prompt": "玉泉校区一共有几家麦斯威餐厅？", "options": ["0 家", "1 家", "2 家", "3 家"], "answer": "D"},
        {"prompt": "下列四张图片中，哪个是真正的浙江大学校徽？", "options": ["A", "B", "C", "D"], "option_images": ["/assets/game-logo-a.png", "/assets/game-logo-b.png", "/assets/game-logo-c.png", "/assets/game-logo-d.png"], "answer": "A"},
        {"prompt": "以下哪个电话号码是全国反诈热线？", "options": ["95588", "96110", "95233", "97460"], "answer": "B"},
        {"prompt": "玉泉怡膳堂夜宵的供应时间是？", "options": ["21:00～22:00", "20:00～22:00", "19:30～22:00", "19:30～21:30"], "answer": "C"},
        {"prompt": "校园卡的默认密码是？", "options": ["手机号后 6 位", "身份证号后 6 位", "身份证号后 4 位", "随机初始化 6 位"], "answer": "B"},
        {"prompt": "图片中的建筑叫什么？", "image": "/assets/game-starlight.jpeg", "options": ["熠熠生辉灯", "求是塔", "求是灯", "灿若星辰灯"], "answer": "D"},
    ],
    "2": [
        {"prompt": "国有成均 在浙之滨 昔言求是 实启尔求真 习坎示教 始见经纶", "song": "浙江大学校歌", "options": ["无曰一是 无曰随真", "无曰已是 无曰随真", "无曰一是 无曰遂真", "无曰已是 无曰遂真"], "answer": "D"},
        {"prompt": "我祈祷拥有一颗透明的心灵 和会流泪的眼睛", "song": "逃跑计划《夜空中最亮的星》", "options": ["给我再去相信的勇气", "给我再去拥抱的勇气", "给我愿意相信的勇气", "给我再去奔跑的勇气"], "answer": "A"},
        {"prompt": "叠个千纸鹤再系个红飘带 愿善良的人们天天好运来", "song": "《好运来》", "options": ["你健康生活美你勤劳都常在", "你勤劳生活好你健康都常在", "你勤劳生活美你健康春常在", "你勤劳生活美你健康都常在"], "answer": "C"},
        {"prompt": "我恭喜你发财 我恭喜你精彩 最好的请过来 不好的请走开", "song": "刘德华《恭喜发财》", "options": ["礼多人不来", "礼多人不怪", "礼多你不怪", "礼多人喝彩"], "answer": "B"},
        {"prompt": "朋友一生一起走 那些日子不再有", "song": "周华健《朋友》", "options": ["一首歌一辈子", "一杯酒一辈子", "一句话一辈子", "一句话一首歌"], "answer": "C"},
        {"prompt": "我终于看到 所有梦想都开花", "song": "张韶涵《隐形的翅膀》", "options": ["哪里会有梦就飞多远吧", "追逐的年轻歌声多美妙", "追逐的年轻歌声多嘹亮", "哪里会有风就飞多远吧"], "answer": "C"},
        {"prompt": "这舞台的中央 有我才闪亮 有我才能发着光 跟着我左手右手一个慢动作", "song": "TFBOYS《青春修炼手册》", "options": ["右手左手慢动作重播", "左手右手慢动作重播", "右手左手慢动作重做", "左手右手慢动作重做"], "answer": "A"},
        {"prompt": "我的心一直温习说服自己 最怕你忽然说要放弃 爱真的需要勇气", "song": "梁静茹《勇气》", "options": ["来战胜流言蜚语", "来面对流言蜚语", "来战胜一切非议", "来面对一切非议"], "answer": "B"},
        {"prompt": "最初的梦想 紧握在手上 最想要去的地方 怎么能在半路就返航 最初的梦想", "song": "范玮琪《最初的梦想》", "options": ["绝对要到达", "绝对可以到达", "绝对能到达", "绝对会到达"], "answer": "D"},
        {"prompt": "随风奔跑自由是方向， 追逐雷和闪电的力量。 把浩瀚的海洋装进我胸膛", "song": "羽泉、黄征《奔跑》", "options": ["即使再小的帆也能远航", "即使小小的帆也能远航", "即使再小的我也能远航", "即使再小的梦也能远航"], "answer": "A"},
    ],
}


def initial_game(number):
    return {
        "number": number,
        "run_id": uuid.uuid4().hex,
        "title": "趣味问答" if number == 1 else "歌词接龙",
        "phase": "idle",
        "question_index": -1,
        "question_started_at": 0,
        "reveal_started_at": 0,
        "participants": {},
        "answers": {},
        "submitted_count": 0,
        "winners": [],
        "results_published": False,
    }


def initial_state():
    return {
        "mode": "lottery",
        "active_round": 1,
        "active_game": 1,
        "collecting": True,
        "rounds": {
            "1": {"title": "新年祝福", "prize": "三等奖", "max_winners": sum(LOTTERY_BATCH_SIZES), "drawn": 0, "show_results": False, "replay_blessings": False, "batch_sizes": list(LOTTERY_BATCH_SIZES), "batches_drawn": 0, "draw_complete": False},
            "2": {"title": "新年愿望", "prize": "二等奖", "max_winners": 2, "drawn": 0},
            "3": {"title": "神秘新年道具", "prize": "一等奖", "max_winners": 1, "drawn": 0},
        },
        "messages": [],
        "gift_receipts": [],
        "winners": [],
        "claims": {},
        "round_one_run_id": uuid.uuid4().hex,
        "games": {"1": initial_game(1), "2": initial_game(2)},
        "_game_journal_seq": 0,
        "last_event": "欢迎来到新年晚会抽奖系统",
    }


state = read_json(STATE_FILE, initial_state())
state.setdefault("mode", "lottery")
state.setdefault("active_game", 1)
state.setdefault("games", {"1": initial_game(1), "2": initial_game(2)})
for game_number in (1, 2):
    state["games"].setdefault(str(game_number), initial_game(game_number))
state.setdefault("gift_receipts", [])
state.setdefault("claims", {})
state.setdefault("round_one_run_id", uuid.uuid4().hex)
state.setdefault("_game_journal_seq", 0)
state["rounds"]["1"].setdefault("replay_blessings", False)
state["rounds"]["3"].update({"title": "神秘新年道具", "prize": "一等奖", "max_winners": 1})
state_lock = threading.RLock()
journal_failed = False
listeners = set()
listeners_lock = threading.Lock()
emit_condition = threading.Condition()
emit_deadline = None
roster_lookup = {(item.get("name"), item.get("student_id")) for item in roster}


def replay_game_journal():
    checkpoint = int(state["_game_journal_seq"])
    latest = checkpoint
    if GAME_JOURNAL_FILE.exists():
        with GAME_JOURNAL_FILE.open("rb+") as journal:
            valid_end = 0
            while line := journal.readline():
                if not line.endswith(b"\n"):
                    journal.truncate(valid_end)
                    break
                valid_end = journal.tell()
                event = json.loads(line)
                sequence = int(event["seq"])
                if sequence <= latest:
                    continue
                latest = sequence
                if event["kind"] == "blessing":
                    if event["run_id"] == state["round_one_run_id"]:
                        claim = event["claim"]
                        state["claims"][claim["token"]] = claim
                        state["messages"].append(event["message"])
                        state["messages"] = state["messages"][-MAX_VISIBLE_MESSAGES:]
                        state["last_event"] = f"{claim['name']} 送来了新年祝福"
                    continue
                game = state["games"].get(str(event["game"]))
                if not game or game["run_id"] != event["run_id"]:
                    continue
                player_id = event.get("player_id", event.get("student_id"))
                if event["kind"] == "join":
                    game["participants"][player_id] = event["participant"]
                    game["answers"].setdefault(player_id, {})
                elif event["kind"] == "answer":
                    game["answers"].setdefault(player_id, {})[str(event["question_index"])] = event["record"]
                    if "claim" in event:
                        claim = event["claim"]
                        game["participants"][player_id]["claim_token"] = claim["token"]
                        state["claims"][claim["token"]] = claim
                else:
                    raise ValueError(f"Unknown game journal event: {event['kind']}")
    state["_game_journal_seq"] = latest
    for game in state["games"].values():
        current_key = str(game.get("question_index", -1))
        game["submitted_count"] = sum(current_key in answers for answers in game["answers"].values())


replay_game_journal()


def mask_claim_token(token):
    parts = token.split("-")
    if len(parts) == 5 and parts[0] == "NY" and all(len(part) == 4 for part in parts[1:]):
        return f"NY-{parts[1]}-***-{parts[-1]}"
    return "***"


def restore_round_one_winners():
    # Older snapshots mixed draws from several runs. Match by private claim, never nickname.
    run_id = state["round_one_run_id"]
    lottery_tokens = {
        claim["participant_id"]: token
        for token, claim in state["claims"].items()
        if claim.get("kind") == "lottery" and claim.get("run_id") == run_id
        and claim.get("participant_id") and claim.get("won")
    }
    winners = []
    batch_positions = {}
    for winner in state["winners"]:
        if winner.get("round") == 1:
            if winner.get("run_id", run_id) != run_id:
                continue
            token = lottery_tokens.pop(winner.get("participant_id"), None)
            if not token:
                continue
            winner["run_id"] = run_id
            winner["masked_token"] = mask_claim_token(token)
            batch = winner.setdefault("batch", 1)
            position = batch_positions.get(batch, 0)
            batch_positions[batch] = position + 1
            claim = state["claims"][token]
            if not claim.get("prize_id") and 1 <= batch <= len(LOTTERY_BATCH_PRIZES):
                prizes = LOTTERY_BATCH_PRIZES[batch - 1]
                if position < len(prizes):
                    claim["prize_id"] = prizes[position]
        winners.append(winner)
    state["winners"] = winners
    first = state["rounds"]["1"]
    first["drawn"] = sum(item["round"] == 1 for item in winners)
    first["batch_sizes"] = list(LOTTERY_BATCH_SIZES)
    first["max_winners"] = sum(LOTTERY_BATCH_SIZES)
    first["draw_complete"] = first.get("draw_complete", False) or first["drawn"] >= first["max_winners"]
    first["batches_drawn"] = len(LOTTERY_BATCH_SIZES) if first["draw_complete"] else max((item["batch"] for item in winners if item["round"] == 1), default=0)
    first["show_results"] = first["drawn"] > 0 and not state["collecting"] and first.get("show_results", True)


restore_round_one_winners()
issued_claim_tokens = set(state["claims"])
round_one_checkins = {
    (claim["run_id"], claim["checkin_hash"]): token
    for token, claim in state["claims"].items()
    if claim.get("kind") == "lottery" and claim.get("checkin_hash")
}
lottery_participation = {
    claim["participation_token"]: token
    for token, claim in state["claims"].items()
    if claim.get("kind") == "lottery" and claim.get("participation_token")
}


def append_journal_event(kind, **details):
    global journal_failed

    if journal_failed:
        raise OSError("Game journal is unavailable until restart")
    sequence = int(state["_game_journal_seq"]) + 1
    event = {"seq": sequence, "kind": kind, **details}
    data = (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(GAME_JOURNAL_FILE, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            if os.write(descriptor, data) != len(data):
                raise OSError("Short game journal write")
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        journal_failed = True
        raise
    state["_game_journal_seq"] = sequence


def append_game_event(kind, number, game, player_id, **details):
    append_journal_event(kind, game=number, run_id=game["run_id"], player_id=player_id, **details)


def new_claim_token():
    alphabet = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
    while True:
        characters = "".join(secrets.choice(alphabet) for _ in range(16))
        token = "NY-" + "-".join(characters[index:index + 4] for index in range(0, 16, 4))
        if token not in issued_claim_tokens:
            issued_claim_tokens.add(token)
            return token


class EventClient:
    def __init__(self, stream):
        self.stream = stream
        self.lock = threading.Lock()

    def send(self, payload):
        with self.lock:
            self.stream.write(payload)
            self.stream.flush()


def game_join_open(game):
    phase = game["phase"]
    return phase in ("lobby", "question") or (
        phase == "reveal"
        and game["question_index"] + 1 < len(GAME_QUESTIONS[str(game["number"])])
    )


def public_state():
    with state_lock:
        result = json.loads(json.dumps({
            key: value for key, value in state.items()
            if key not in ("games", "gift_receipts", "claims", "_game_journal_seq")
        }, ensure_ascii=False))
        result["gift_receipt_count"] = len(state["gift_receipts"])
        result["gift_pool_count"] = len(gifts)
        result["roster_count"] = len(roster)
        game_number = str(result.get("active_game", 1))
        game = state["games"][game_number]
        public_game = {
            "number": game["number"],
            "run_id": game.get("run_id", ""),
            "title": game["title"],
            "phase": game["phase"],
            "join_open": game_join_open(game),
            "question_index": game["question_index"],
            "question_started_at": game["question_started_at"],
            "reveal_started_at": game.get("reveal_started_at", 0),
            "question_count": len(GAME_QUESTIONS[game_number]),
            "participant_count": len(game["participants"]),
            "submitted_count": game["submitted_count"],
            "winners": json.loads(json.dumps(game["winners"], ensure_ascii=False)),
        }
        if game["phase"] in ("question", "reveal", "finished") and 0 <= game["question_index"] < len(GAME_QUESTIONS[game_number]):
            question = GAME_QUESTIONS[game_number][game["question_index"]]
            public_game["question"] = {
                key: value for key, value in question.items()
                if key != "answer" or game["phase"] in ("reveal", "finished")
            }
            public_game["question"]["duration"] = GAME_QUESTION_SECONDS
        result["game"] = public_game
        return result


def persist():
    with state_lock:
        write_json(STATE_FILE, state)


def broadcast_state():
    with listeners_lock:
        clients = list(listeners)
    if not clients:
        return
    payload = f"data: {json.dumps(public_state(), ensure_ascii=False)}\n\n".encode("utf-8")
    stale = []
    for client in clients:
        try:
            client.send(payload)
        except (BrokenPipeError, ConnectionResetError, OSError):
            stale.append(client)
    if stale:
        with listeners_lock:
            for client in stale:
                listeners.discard(client)


def emit(delay=0):
    global emit_deadline
    candidate = time.monotonic() + delay
    with emit_condition:
        if emit_deadline is None or candidate < emit_deadline:
            emit_deadline = candidate
        emit_condition.notify()


def emit_worker():
    global emit_deadline
    while True:
        with emit_condition:
            while emit_deadline is None:
                emit_condition.wait()
            remaining = emit_deadline - time.monotonic()
            if remaining > 0:
                emit_condition.wait(remaining)
                continue
            emit_deadline = None
        try:
            broadcast_state()
        except Exception:
            traceback.print_exc()


def roster_match(name, student_id):
    return (name, student_id) in roster_lookup


def round_number(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value in (1, 2, 3) else None


def sign_presence(value):
    return hmac.new(PRESENCE_SECRET.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def make_presence_token(scope):
    bucket = int(time.time() // PRESENCE_BUCKET_SECONDS)
    signature = sign_presence(f"presence:{scope}:{bucket}")
    return f"{bucket}.{signature}"


def valid_presence_token(scope, token):
    try:
        bucket_text, signature = str(token).split(".", 1)
        bucket = int(bucket_text)
    except (TypeError, ValueError):
        return False
    current_bucket = int(time.time() // PRESENCE_BUCKET_SECONDS)
    if bucket not in (current_bucket, current_bucket - 1):
        return False
    expected = sign_presence(f"presence:{scope}:{bucket}")
    return hmac.compare_digest(signature, expected)


def make_checkin_ticket(scope):
    expires_at = int(time.time()) + CHECKIN_TTL_SECONDS
    nonce = uuid.uuid4().hex
    payload = f"checkin:{scope}:{expires_at}:{nonce}"
    return f"{scope}.{expires_at}.{nonce}.{sign_presence(payload)}"


def valid_checkin_ticket(scope, ticket):
    try:
        ticket_scope, expires_at, nonce, signature = str(ticket).split(".", 3)
        expires_at = int(expires_at)
    except (TypeError, ValueError):
        return False
    if ticket_scope != str(scope) or expires_at < int(time.time()):
        return False
    payload = f"checkin:{ticket_scope}:{expires_at}:{nonce}"
    return hmac.compare_digest(signature, sign_presence(payload))


def make_player_ticket(game_number, player_id):
    expires_at = int(time.time()) + 4 * 60 * 60
    nonce = uuid.uuid4().hex
    payload = f"player:{game_number}:{player_id}:{expires_at}:{nonce}"
    return f"{expires_at}.{nonce}.{sign_presence(payload)}"


def valid_player_ticket(game_number, player_id, ticket):
    try:
        expires_at, nonce, signature = str(ticket).split(".", 2)
        expires_at = int(expires_at)
    except (TypeError, ValueError):
        return False
    if expires_at < int(time.time()):
        return False
    payload = f"player:{game_number}:{player_id}:{expires_at}:{nonce}"
    return hmac.compare_digest(signature, sign_presence(payload))


def normalize_answer(value):
    return "".join(ch for ch in str(value).strip().lower() if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def game_number(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value in (1, 2) else None


def rank_game_participants(number, game):
    questions = GAME_QUESTIONS[str(number)]
    ranked = []
    for player_id, participant in game["participants"].items():
        if not participant.get("claim_token"):
            continue
        answers = game["answers"].get(player_id, {})
        correct_count = 0
        total_ms = 0
        for index in range(len(questions)):
            answer = answers.get(str(index))
            if answer is None:
                total_ms += GAME_QUESTION_SECONDS * 1000
            else:
                correct_count += int(bool(answer.get("correct")))
                total_ms += max(0, int(answer.get("elapsed_ms", 0)))
        ranked.append({
            "name": participant["name"],
            "player_id": player_id,
            "correct_count": correct_count,
            "time_ms": total_ms,
            "time": f"{total_ms / 1000:.2f}s",
        })
    ranked.sort(key=lambda item: (-item["correct_count"], item["time_ms"], item["player_id"]))
    return ranked[:30]


def claim_info(claim):
    return {
        "name": claim["name"],
        "kind": claim["kind"],
        "number": claim["number"],
        "won": bool(claim.get("won")),
        "prize": LOTTERY_PRIZES.get(claim.get("prize_id"), claim.get("prize", "")),
        "redeemed": bool(claim.get("redeemed")),
    }


def schedule_question_reveal(number, question_index, started_at):
    def reveal():
        with state_lock:
            game = state["games"].get(str(number), {})
            if (
                state.get("mode") != "game"
                or state.get("active_game") != number
                or game.get("phase") != "question"
                or game.get("question_index") != question_index
                or game.get("question_started_at") != started_at
            ):
                return
            game["phase"] = "reveal"
            game["reveal_started_at"] = int(time.time() * 1000)
            state["last_event"] = f"《{game['title']}》第 {question_index + 1} 题公布正确答案"
            persist()
        emit()

    due_at = started_at + GAME_QUESTION_SECONDS * 1000
    timer = threading.Timer(max(0, (due_at - int(time.time() * 1000)) / 1000), reveal)
    timer.daemon = True
    timer.start()


def resume_game_schedule():
    if state.get("mode") != "game":
        return
    number = game_number(state.get("active_game"))
    if not number:
        return
    game = state["games"][str(number)]
    index = game.get("question_index", -1)
    if not 0 <= index < len(GAME_QUESTIONS[str(number)]):
        return
    if game.get("phase") == "question":
        schedule_question_reveal(number, index, game["question_started_at"])


class Handler(BaseHTTPRequestHandler):
    server_version = "NYLottery/0.1"

    def log_message(self, format, *args):
        print(f"[{self.log_date_time_string()}] {format % args}")

    def send_json(self, value, status=HTTPStatus.OK):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, value, status=HTTPStatus.OK):
        body = value.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        token = self.headers.get("X-Admin-Token", "")
        query_token = parse_qs(urlparse(self.path).query).get("token", [""])[0]
        return ADMIN_TOKEN and (token == ADMIN_TOKEN or query_token == ADMIN_TOKEN)

    def screen_authorized(self):
        screen_token = self.headers.get("X-Screen-Token", "")
        admin_token = self.headers.get("X-Admin-Token", "")
        return (
            SCREEN_TOKEN and hmac.compare_digest(screen_token, SCREEN_TOKEN)
        ) or (
            ADMIN_TOKEN and hmac.compare_digest(admin_token, ADMIN_TOKEN)
        )

    def side_screen_authorized(self):
        side_token = self.headers.get("X-Side-Screen-Token", "").encode("utf-8")
        expected = hmac.new(SCREEN_TOKEN.encode("utf-8"), b"side-screen-display", hashlib.sha256).hexdigest()[:32]
        return (SCREEN_TOKEN and hmac.compare_digest(side_token, expected.encode("ascii"))) or self.screen_authorized()

    def send_presence(self, scope, path):
        token = make_presence_token(scope)
        bucket = int(token.partition(".")[0])
        now = time.time()
        self.send_json({
            "path": f"{path}#presence={token}",
            "refresh_after": max(0, (bucket + 1) * PRESENCE_BUCKET_SECONDS - now),
            "expires_in": max(0, (bucket + 2) * PRESENCE_BUCKET_SECONDS - now),
        })

    def send_side_screen_presence(self, requested_scope):
        with state_lock:
            number = state["active_game"]
            scope = f"game{number}"
            game = state["games"][str(number)]
            available = state["mode"] == "game" and requested_scope == scope and game_join_open(game)
        if not available:
            self.send_json({"error": "当前游戏暂未开放参与"}, HTTPStatus.CONFLICT)
            return
        self.send_presence(scope, f"/game?game={number}")

    def read_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 2_000_000:
            raise ValueError("请求内容过大")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8")) if raw else {}

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/side-screen/presence":
            if not self.side_screen_authorized():
                self.send_json({"error": "请使用侧屏专用网址"}, HTTPStatus.UNAUTHORIZED)
                return
            self.send_side_screen_presence(parse_qs(parsed.query).get("scope", [""])[0])
            return
        if parsed.path == "/api/screen/presence":
            if not self.screen_authorized():
                self.send_json({"error": "需要现场大屏凭证"}, HTTPStatus.UNAUTHORIZED)
                return
            query = parse_qs(parsed.query)
            requested_scope = query.get("scope", [""])[0]
            if requested_scope.startswith("game"):
                number = game_number(requested_scope[4:])
                if not number:
                    self.send_json({"error": "游戏轮次不合法"}, HTTPStatus.BAD_REQUEST)
                    return
                scope = f"game{number}"
                path = f"/game?game={number}"
            else:
                round_value = round_number(query.get("round", [""])[0])
                if not round_value:
                    self.send_json({"error": "轮次不合法"}, HTTPStatus.BAD_REQUEST)
                    return
                scope = f"round{round_value}"
                path = f"/join?round={round_value}"
            self.send_presence(scope, path)
            return
        if parsed.path == "/api/screen/clock":
            self.send_json({"server_time_ms": time.time_ns() // 1_000_000})
            return
        if parsed.path == "/api/state":
            self.send_json(public_state())
            return
        if parsed.path == "/api/screen/blessings":
            self.send_blessing_replay(parse_qs(parsed.query).get("run_id", [""])[0])
            return
        if parsed.path == "/api/events":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.connection.settimeout(5)
            client = EventClient(self.wfile)
            try:
                with client.lock:
                    payload = f"data: {json.dumps(public_state(), ensure_ascii=False)}\n\n".encode("utf-8")
                    with listeners_lock:
                        listeners.add(client)
                    client.stream.write(payload)
                    client.stream.flush()
                while True:
                    time.sleep(20)
                    client.send(b": keep-alive\n\n")
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with listeners_lock:
                    listeners.discard(client)
            return
        if parsed.path == "/api/roster":
            if not self.authorized():
                self.send_json({"error": "需要后台口令"}, HTTPStatus.UNAUTHORIZED)
                return
            self.send_json({"roster": roster})
            return
        if parsed.path == "/api/admin/gifts":
            if not self.authorized():
                self.send_json({"error": "需要后台口令"}, HTTPStatus.UNAUTHORIZED)
                return
            self.send_json({"gifts": gifts})
            return
        if parsed.path in ("/", "/screen"):
            self.serve_file("screen.html")
            return
        if parsed.path in ("/side-screen", "/left-screen", "/right-screen"):
            self.serve_file("side-screen.html")
            return
        if parsed.path == "/join":
            self.serve_file("join.html")
            return
        if parsed.path == "/game":
            self.serve_file("game.html")
            return
        if parsed.path == "/admin":
            self.serve_file("admin.html")
            return
        self.serve_static(parsed.path)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            body = self.read_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/presence/checkin":
            self.create_checkin(body)
            return
        if parsed.path == "/api/submit":
            self.submit(body)
            return
        if parsed.path == "/api/lottery/result":
            self.lottery_result(body)
            return
        if parsed.path == "/api/game/join":
            self.join_game(body)
            return
        if parsed.path == "/api/game/answer":
            self.answer_game(body)
            return
        if parsed.path == "/api/game/claim":
            self.game_claim(body)
            return
        if parsed.path == "/api/claim/status":
            self.claim_status(body)
            return
        if parsed.path.startswith("/api/admin/") and not self.authorized():
            self.send_json({"error": "需要后台口令"}, HTTPStatus.UNAUTHORIZED)
            return
        if parsed.path == "/api/admin/round":
            self.change_round(body)
            return
        if parsed.path == "/api/admin/draw":
            self.draw_winner(body)
            return
        if parsed.path == "/api/admin/roster":
            self.update_roster(body)
            return
        if parsed.path == "/api/admin/gifts":
            self.update_gifts(body)
            return
        if parsed.path == "/api/admin/reset":
            self.reset_state()
            return
        if parsed.path == "/api/admin/game":
            self.control_game(body)
            return
        if parsed.path == "/api/admin/claim":
            self.admin_claim(body)
            return
        self.send_json({"error": "未找到接口"}, HTTPStatus.NOT_FOUND)

    def submit(self, body):
        name = str(body.get("nickname") or body.get("name") or "").strip()
        student_id = str(body.get("student_id", "")).strip()
        text = str(body.get("text", "")).strip()
        with state_lock:
            current_round = state["active_round"]
            if not name or len(name) > 24 or (current_round != 1 and not student_id):
                self.send_json({"error": "请填写昵称" if current_round == 1 else "请完整填写姓名和学号"}, HTTPStatus.BAD_REQUEST)
                return
            if not valid_checkin_ticket(f"round{current_round}", body.get("checkin_token", "")):
                self.send_json({"error": "请重新扫描现场大屏二维码后参与抽奖"}, HTTPStatus.FORBIDDEN)
                return
            if state["mode"] != "lottery" or not state["collecting"]:
                self.send_json({"error": "本轮暂时停止收集，请等待主持人继续"}, HTTPStatus.CONFLICT)
                return
            if current_round == 3:
                self.receive_gift(name, student_id)
                return
            if not text:
                self.send_json({"error": "请填写要发送的内容"}, HTTPStatus.BAD_REQUEST)
                return
            if len(text) > 80:
                self.send_json({"error": "内容最多 80 个字"}, HTTPStatus.BAD_REQUEST)
                return
            if current_round == 2 and not roster_match(name, student_id):
                self.send_json({"error": "姓名和学号不在学院名单中，请检查后重试"}, HTTPStatus.FORBIDDEN)
                return
            message = {
                "id": str(uuid.uuid4()),
                "round": current_round,
                "name": name,
                "text": text,
                "created_at": int(time.time()),
            }
            if current_round == 1:
                if state["rounds"]["1"]["draw_complete"]:
                    self.send_json({"error": "本场抽奖已结束"}, HTTPStatus.CONFLICT)
                    return
                checkin_hash = hashlib.sha256(str(body.get("checkin_token", "")).encode("utf-8")).hexdigest()
                participation_token = str(body.get("participation_token", "")).strip()
                legacy_token = str(body.get("claim_token", "")).strip().upper()
                if participation_token:
                    token = lottery_participation.get(participation_token)
                    if not token:
                        self.send_json({"error": "参与记录已失效，请重新扫码"}, HTTPStatus.FORBIDDEN)
                        return
                elif legacy_token:
                    token = legacy_token
                else:
                    token = round_one_checkins.get((state["round_one_run_id"], checkin_hash), "")
                existing = state["claims"].get(token) if token else None
                if token and (not existing or existing["kind"] != "lottery" or existing["run_id"] != state["round_one_run_id"]):
                    self.send_json({"error": "领奖令牌与当前轮次不匹配，请检查后重试"}, HTTPStatus.FORBIDDEN)
                    return
                if not existing:
                    token = new_claim_token()
                claim = {
                    **(existing or {}),
                    "token": token,
                    "kind": "lottery",
                    "number": 1,
                    "run_id": state["round_one_run_id"],
                    "participant_id": existing["participant_id"] if existing else uuid.uuid4().hex,
                    "name": name,
                    "text": text,
                    "issued_at": existing["issued_at"] if existing else int(time.time()),
                    "participation_token": (existing or {}).get("participation_token") or secrets.token_urlsafe(32),
                    "checkin_hash": checkin_hash,
                    "won": existing.get("won", False) if existing else False,
                    "redeemed": existing.get("redeemed", False) if existing else False,
                }
                try:
                    append_journal_event("blessing", run_id=state["round_one_run_id"], claim=claim, message=message)
                except OSError:
                    self.send_json({"error": "暂时无法保存祝福，请稍后重试"}, HTTPStatus.SERVICE_UNAVAILABLE)
                    return
                state["claims"][token] = claim
                lottery_participation[claim["participation_token"]] = token
                round_one_checkins[(claim["run_id"], checkin_hash)] = token
            else:
                message["student_id"] = student_id
            state["messages"].append(message)
            state["messages"] = state["messages"][-MAX_VISIBLE_MESSAGES:]
            state["last_event"] = f"{name} 送来了新年{state['rounds'][str(current_round)]['title']}"
            if current_round != 1:
                persist()
        emit(0.25 if current_round == 1 else 0)
        result = {"ok": True, "message": message}
        if current_round == 1:
            result.update({
                "participation_token": claim["participation_token"],
                "participant_id": claim["participant_id"],
                "run_id": claim["run_id"],
            })
        self.send_json(result)

    def lottery_result(self, body):
        participation_token = str(body.get("participation_token", "")).strip()
        legacy_token = str(body.get("claim_token", "")).strip().upper()
        with state_lock:
            token = lottery_participation.get(participation_token) if participation_token else legacy_token
            claim = state["claims"].get(token)
            if not claim or claim["kind"] != "lottery":
                self.send_json({"error": "未找到本次抽奖的参与记录"}, HTTPStatus.NOT_FOUND)
                return
            current_run = claim["run_id"] == state["round_one_run_id"]
            result = {"ok": True, "run_id": claim["run_id"], "participant_id": claim["participant_id"]}
            if claim.get("won"):
                result.update({
                    "status": "won",
                    "claim_token": claim["token"],
                    "name": claim["name"],
                    "prize_id": claim.get("prize_id", ""),
                    "prize": LOTTERY_PRIZES.get(claim.get("prize_id"), claim.get("prize", "三等奖")),
                })
            elif not current_run:
                result["status"] = "closed"
            elif state["rounds"]["1"]["draw_complete"] and state["rounds"]["1"]["drawn"]:
                result["status"] = "lost"
            else:
                result["status"] = "pending"
        self.send_json(result)

    def create_checkin(self, body):
        requested_scope = str(body.get("scope", "")).strip()
        if requested_scope.startswith("game"):
            number = game_number(requested_scope[4:])
            scope = f"game{number}" if number else ""
        else:
            round_value = round_number(body.get("round"))
            scope = f"round{round_value}" if round_value else ""
        if not scope or not valid_presence_token(scope, body.get("presence_token", "")):
            self.send_json({"error": "现场二维码已过期，请重新扫描大屏"}, HTTPStatus.FORBIDDEN)
            return
        with state_lock:
            if scope.startswith("game"):
                game = state["games"][str(number)]
                if state["mode"] != "game" or state["active_game"] != number or not game_join_open(game):
                    self.send_json({"error": "当前游戏暂未开放参与"}, HTTPStatus.CONFLICT)
                    return
            elif round_value != state["active_round"] or not state["collecting"] or state["mode"] != "lottery":
                    self.send_json({"error": "当前轮次暂未开放参与"}, HTTPStatus.CONFLICT)
                    return
        self.send_json({
            "ok": True,
            "checkin_token": make_checkin_ticket(scope),
            "expires_in": CHECKIN_TTL_SECONDS,
        })

    def join_game(self, body):
        number = game_number(body.get("game"))
        name = str(body.get("nickname") or body.get("name") or "").strip()
        if not number or not name or len(name) > 24:
            self.send_json({"error": "请填写不超过 24 个字的昵称"}, HTTPStatus.BAD_REQUEST)
            return
        if not valid_checkin_ticket(f"game{number}", body.get("checkin_token", "")):
            self.send_json({"error": "请重新扫描现场大屏二维码后参与游戏"}, HTTPStatus.FORBIDDEN)
            return
        with state_lock:
            game = state["games"][str(number)]
            if state["mode"] != "game" or state["active_game"] != number or not game_join_open(game):
                self.send_json({"error": "当前游戏暂未开放参与"}, HTTPStatus.CONFLICT)
                return
            player_id = uuid.uuid4().hex
            participant = {
                "name": name,
                "player_id": player_id,
                "joined_at": int(time.time() * 1000),
            }
            try:
                append_game_event("join", number, game, player_id, participant=participant)
            except OSError:
                self.send_json({"error": "暂时无法保存参与记录，请稍后重试"}, HTTPStatus.SERVICE_UNAVAILABLE)
                return
            game["participants"][player_id] = participant
            game["answers"].setdefault(player_id, {})
            state["last_event"] = f"{name} 加入了游戏《{game['title']}》"
        emit(0.25)
        self.send_json({
            "ok": True,
            "player_id": player_id,
            "player_token": make_player_ticket(number, player_id),
            "game": public_state()["game"],
        })

    def answer_game(self, body):
        number = game_number(body.get("game"))
        player_id = str(body.get("player_id", "")).strip()
        answer = str(body.get("answer", "")).strip()
        question_index = body.get("question_index")
        if not number or not player_id or not answer or not valid_player_ticket(number, player_id, body.get("player_token", "")):
            self.send_json({"error": "答题身份已失效，请重新扫码加入"}, HTTPStatus.FORBIDDEN)
            return
        with state_lock:
            game = state["games"][str(number)]
            participant = game["participants"].get(player_id)
            if not participant:
                self.send_json({"error": "请先加入游戏"}, HTTPStatus.FORBIDDEN)
                return
            key = str(question_index)
            answers = game["answers"].setdefault(player_id, {})
            if key in answers:
                self.send_json({"ok": True, "already_submitted": True, "run_id": game["run_id"]})
                return
            if state["mode"] != "game" or state["active_game"] != number or game["phase"] != "question":
                self.send_json({"error": "当前没有正在作答的题目"}, HTTPStatus.CONFLICT)
                return
            if question_index != game["question_index"]:
                self.send_json({"error": "题目已经切换，请查看当前题目"}, HTTPStatus.CONFLICT)
                return
            question = GAME_QUESTIONS[str(number)][question_index]
            if number == 2 and question.get("options"):
                answer = answer.upper()
                if answer not in ("A", "B", "C", "D"):
                    self.send_json({"error": "请选择 A、B、C 或 D 选项"}, HTTPStatus.BAD_REQUEST)
                    return
            elapsed_ms = max(0, int(time.time() * 1000) - int(game["question_started_at"]))
            if elapsed_ms >= GAME_QUESTION_SECONDS * 1000:
                self.send_json({"error": "本题答题时间已结束"}, HTTPStatus.CONFLICT)
                return
            correct = normalize_answer(answer) == normalize_answer(question["answer"])
            record = {
                "answer": answer,
                "correct": correct,
                "elapsed_ms": elapsed_ms,
                "submitted_at": int(time.time() * 1000),
            }
            token = participant.get("claim_token") or new_claim_token()
            claim = None
            if "claim_token" not in participant:
                claim = {
                    "token": token,
                    "kind": "game",
                    "number": number,
                    "run_id": game["run_id"],
                    "participant_id": player_id,
                    "name": participant["name"],
                    "issued_at": int(time.time()),
                    "won": False,
                    "redeemed": False,
                }
            try:
                details = {"question_index": question_index, "record": record}
                if claim:
                    details["claim"] = claim
                append_game_event("answer", number, game, player_id, **details)
            except OSError:
                self.send_json({"error": "暂时无法保存答案，请稍后重试"}, HTTPStatus.SERVICE_UNAVAILABLE)
                return
            answers[key] = record
            if claim:
                participant["claim_token"] = token
                state["claims"][token] = claim
            game["submitted_count"] += 1
            result = {"ok": True, "run_id": game["run_id"]}
        emit(0.25)
        self.send_json(result)

    def game_claim(self, body):
        number = game_number(body.get("game"))
        player_id = str(body.get("player_id", "")).strip()
        if not number or not player_id or not valid_player_ticket(number, player_id, body.get("player_token", "")):
            self.send_json({"error": "答题身份已失效"}, HTTPStatus.FORBIDDEN)
            return
        with state_lock:
            game = state["games"][str(number)]
            participant = game["participants"].get(player_id)
            if participant:
                claim = state["claims"].get(participant.get("claim_token"))
            else:
                claim = next((item for item in state["claims"].values()
                              if item["kind"] == "game" and item["number"] == number and item["participant_id"] == player_id), None)
            submitted = bool(claim and claim["run_id"] == game["run_id"]
                             and str(body.get("question_index")) in game["answers"].get(player_id, {}))
            result = {"ok": True, "run_id": claim["run_id"] if claim else game["run_id"],
                      "name": claim["name"] if claim else "", "submitted": submitted}
            if claim and claim.get("won"):
                result.update({"status": "won", "claim_token": claim["token"]})
            elif not participant or game["phase"] == "results" or game.get("results_published"):
                result["status"] = "lost"
            else:
                result["status"] = "pending"
            self.send_json(result)

    def control_game(self, body):
        number = game_number(body.get("game"))
        action = str(body.get("action", ""))
        if not number or action not in ("lobby", "start", "next", "results", "idle"):
            self.send_json({"error": "游戏轮次或操作不合法"}, HTTPStatus.BAD_REQUEST)
            return
        schedule_args = None
        with state_lock:
            game = state["games"][str(number)]
            if action == "next":
                if (
                    state["mode"] != "game"
                    or state["active_game"] != number
                    or body.get("run_id", game["run_id"]) != game["run_id"]
                    or body.get("question_index", game["question_index"]) != game["question_index"]
                ):
                    self.send_json({"error": "当前题目已变化，请刷新后再试"}, HTTPStatus.CONFLICT)
                    return
                if game["phase"] != "reveal":
                    self.send_json({"error": "请等本题公布答案后再切题"}, HTTPStatus.CONFLICT)
                    return
                if game["question_index"] + 1 >= len(GAME_QUESTIONS[str(number)]):
                    self.send_json({"error": "已经是最后一题，请公布胜利名单"}, HTTPStatus.CONFLICT)
                    return
            state["mode"] = "game"
            state["active_game"] = number
            if action == "lobby":
                state["games"][str(number)] = initial_game(number)
                game = state["games"][str(number)]
                game["phase"] = "lobby"
                state["last_event"] = f"游戏第 {number} 轮《{game['title']}》开始扫码"
            elif action == "idle":
                game["phase"] = "idle"
                state["last_event"] = f"游戏第 {number} 轮待机"
            elif action in ("start", "next"):
                next_index = 0 if action == "start" else game["question_index"] + 1
                game["phase"] = "question"
                game["question_index"] = next_index
                game["question_started_at"] = int(time.time() * 1000)
                game["reveal_started_at"] = 0
                game["submitted_count"] = 0
                state["last_event"] = f"《{game['title']}》第 {next_index + 1} 题开始"
                schedule_args = (number, next_index, game["question_started_at"])
            elif action == "results":
                game["winners"] = rank_game_participants(number, game)
                for claim in state["claims"].values():
                    if claim["kind"] == "game" and claim["number"] == number and claim["run_id"] == game["run_id"]:
                        claim["won"] = False
                        claim.pop("prize", None)
                for winner in game["winners"]:
                    token = game["participants"][winner["player_id"]]["claim_token"]
                    state["claims"][token]["won"] = True
                    state["claims"][token]["prize"] = "游戏胜利"
                game["phase"] = "results"
                game["results_published"] = True
                state["last_event"] = f"《{game['title']}》公布胜利名单"
            persist()
        emit()
        if schedule_args:
            schedule_question_reveal(*schedule_args)
        self.send_json({"ok": True, "state": public_state()})

    def receive_gift(self, name, student_id):
        existing = next(
            (item for item in state["gift_receipts"] if item["student_id"] == student_id),
            None,
        )
        if existing:
            self.send_json({
                "ok": True,
                "already_received": True,
                "gift": existing["gift"],
                "message": existing,
            })
            return
        if not gifts:
            self.send_json({"error": "礼物池暂时为空，请联系现场工作人员"}, HTTPStatus.CONFLICT)
            return
        gift = random.choice(gifts)
        receipt = {
            "id": str(uuid.uuid4()),
            "round": 3,
            "name": name,
            "student_id": student_id,
            "text": f"查收了「{gift['name']}」",
            "gift": json.loads(json.dumps(gift, ensure_ascii=False)),
            "created_at": int(time.time()),
        }
        state["gift_receipts"].append(receipt)
        state["messages"].append(receipt)
        state["messages"] = state["messages"][-MAX_VISIBLE_MESSAGES:]
        state["last_event"] = f"{name} 查收了计算机学院送出的{gift['name']}"
        persist()
        emit()
        self.send_json({"ok": True, "gift": gift, "message": receipt})

    def claim_status(self, body):
        token = str(body.get("claim_token", "")).strip().upper()
        with state_lock:
            claim = state["claims"].get(token)
            if not claim:
                self.send_json({"error": "未找到这个领奖令牌"}, HTTPStatus.NOT_FOUND)
                return
            self.send_json({"ok": True, "claim": claim_info(claim)})

    def admin_claim(self, body):
        token = str(body.get("claim_token", "")).strip().upper()
        action = str(body.get("action", "verify"))
        if action not in ("verify", "redeem"):
            self.send_json({"error": "领奖操作不合法"}, HTTPStatus.BAD_REQUEST)
            return
        with state_lock:
            claim = state["claims"].get(token)
            if not claim:
                self.send_json({"error": "未找到这个领奖令牌"}, HTTPStatus.NOT_FOUND)
                return
            if action == "redeem":
                if not claim.get("won"):
                    self.send_json({"error": "该令牌尚未中奖或获得游戏胜利"}, HTTPStatus.CONFLICT)
                    return
                if not claim.get("redeemed"):
                    claim["redeemed"] = True
                    claim["redeemed_at"] = int(time.time())
                    persist()
            self.send_json({"ok": True, "claim": claim_info(claim)})

    def send_blessing_replay(self, run_id):
        if not self.screen_authorized():
            self.send_json({"error": "需要现场大屏凭证"}, HTTPStatus.UNAUTHORIZED)
            return
        with state_lock:
            if (run_id != state["round_one_run_id"] or state["mode"] != "lottery"
                    or state["active_round"] != 1 or state["collecting"]
                    or not state["rounds"]["1"].get("replay_blessings")):
                self.send_json({"error": "当前未开启本场祝福轮播"}, HTTPStatus.CONFLICT)
                return
            # The live feed keeps only 14 rows. Read the saved messages once for
            # the display, without broadcasting the full archive to every phone.
            messages = {}
            try:
                if GAME_JOURNAL_FILE.exists():
                    with GAME_JOURNAL_FILE.open(encoding="utf-8") as journal:
                        for line in journal:
                            event = json.loads(line)
                            if event.get("kind") == "blessing" and event.get("run_id") == run_id:
                                item = event["message"]
                                messages[item["id"]] = {key: item[key] for key in ("id", "round", "name", "text", "created_at")}
            except (OSError, ValueError, KeyError):
                self.send_json({"error": "暂时无法读取已收集的祝福，请稍后重试"}, HTTPStatus.SERVICE_UNAVAILABLE)
                return
            for item in state["messages"]:
                if item["round"] == 1:
                    messages.setdefault(item["id"], {key: item[key] for key in ("id", "round", "name", "text", "created_at")})
            self.send_json({"run_id": run_id, "messages": list(messages.values())})

    def replay_lottery_blessings(self, body):
        with state_lock:
            first = state["rounds"]["1"]
            if (body.get("round") != 1 or body.get("run_id") != state["round_one_run_id"]
                    or body.get("batch") != first["batches_drawn"]
                    or state["mode"] != "lottery" or state["active_round"] != 1 or not first["drawn"]):
                self.send_json({"error": "请在本场三等奖开奖后返回祝福大屏"}, HTTPStatus.CONFLICT)
                return
            state["collecting"] = False
            first["show_results"] = False
            first["replay_blessings"] = True
            state["last_event"] = "循环展示已收集的祝福，观众发送已关闭"
            persist()
        emit()
        self.send_json({"ok": True, "state": public_state()})

    def change_round(self, body):
        if body.get("action") == "replay":
            self.replay_lottery_blessings(body)
            return
        new_round = round_number(body.get("round"))
        action = body.get("action", "start")
        if not new_round or action not in ("start", "pause", "resume"):
            self.send_json({"error": "轮次或操作不合法"}, HTTPStatus.BAD_REQUEST)
            return
        with state_lock:
            same_open_first_round = (action == "start" and new_round == 1 and state["mode"] == "lottery"
                                     and state["active_round"] == 1 and state["collecting"])
            state["mode"] = "lottery"
            state["active_round"] = new_round
            state["collecting"] = action != "pause"
            if new_round == 1:
                state["rounds"]["1"]["show_results"] = False
                state["rounds"]["1"]["replay_blessings"] = False
            if action == "start":
                if not same_open_first_round:
                    state["messages"] = []
                if new_round == 1 and not same_open_first_round:
                    state["round_one_run_id"] = uuid.uuid4().hex
                    state["winners"] = [item for item in state["winners"] if item["round"] != 1]
                    state["rounds"]["1"]["drawn"] = 0
                    state["rounds"]["1"]["batches_drawn"] = 0
                    state["rounds"]["1"]["draw_complete"] = False
                    round_one_checkins.clear()
                if new_round == 3:
                    state["gift_receipts"] = []
                state["last_event"] = f"第 {new_round} 轮开始：{state['rounds'][str(new_round)]['title']}"
            elif action == "pause":
                state["last_event"] = f"第 {new_round} 轮已暂停，准备抽奖"
            else:
                state["last_event"] = f"第 {new_round} 轮继续收集"
            persist()
        emit()
        self.send_json({"ok": True, "state": public_state()})

    def draw_lottery_batch(self, body):
        # Called with state_lock held so concurrent requests cannot draw the same batch.
        round_state = state["rounds"]["1"]
        batch = round_state["batches_drawn"] + 1
        if batch > len(LOTTERY_BATCH_SIZES):
            self.send_json({"error": "两批抽奖均已完成，共 50 个名额"}, HTTPStatus.CONFLICT)
            return
        if body.get("run_id") != state["round_one_run_id"] or body.get("batch") != batch:
            self.send_json({"error": "抽奖场次或批次已更新，请刷新后台后重试"}, HTTPStatus.CONFLICT)
            return
        eligible = [
            item for item in state["claims"].values()
            if item["kind"] == "lottery" and item["run_id"] == state["round_one_run_id"] and not item.get("won")
        ]
        if not eligible:
            self.send_json({"error": "当前没有可抽取的参与者"}, HTTPStatus.CONFLICT)
            return
        count = min(LOTTERY_BATCH_SIZES[batch - 1], len(eligible))
        selected = random.sample(eligible, count)
        records = [{
            "id": str(uuid.uuid4()), "round": 1, "batch": batch,
            "run_id": state["round_one_run_id"], "prize": round_state["prize"],
            "participant_id": winner["participant_id"], "name": winner["name"], "text": winner["text"],
            "masked_token": mask_claim_token(winner["token"]), "created_at": int(time.time()),
        } for winner in selected]
        previous_claims = [winner.copy() for winner in selected]
        previous_round = round_state.copy()
        previous_collecting, previous_event = state["collecting"], state["last_event"]
        for winner, prize_id in zip(selected, LOTTERY_BATCH_PRIZES[batch - 1]):
            winner["won"] = True
            winner["prize"] = round_state["prize"]
            winner["batch"] = batch
            winner["prize_id"] = prize_id
        state["winners"].extend(records)
        round_state["drawn"] += count
        # If the first pool has fewer than 30 people, award everyone in batch 1
        # and mark the draw complete so nobody can appear in a phantom second batch.
        round_state["draw_complete"] = batch >= len(LOTTERY_BATCH_SIZES) or (batch == 1 and len(eligible) <= count)
        round_state["batches_drawn"] = len(LOTTERY_BATCH_SIZES) if round_state["draw_complete"] else batch
        round_state["show_results"] = True
        round_state["replay_blessings"] = False
        state["collecting"] = False
        state["last_event"] = f"三等奖第 {batch} 批已抽出 {count} 位中奖观众"
        try:
            persist()
        except OSError:
            del state["winners"][-count:]
            round_state.clear()
            round_state.update(previous_round)
            state["collecting"], state["last_event"] = previous_collecting, previous_event
            for winner, previous in zip(selected, previous_claims):
                winner.clear()
                winner.update(previous)
            self.send_json({"error": "开奖结果保存失败，请重试本批开奖"}, HTTPStatus.SERVICE_UNAVAILABLE)
            return
        emit()
        self.send_json({"ok": True, "winners": records, "batch": batch, "state": public_state()})

    def draw_winner(self, body):
        with state_lock:
            if state.get("mode") != "lottery":
                self.send_json({"error": "当前正在进行游戏环节，请先切回抽奖轮次"}, HTTPStatus.CONFLICT)
                return
            current_round = state["active_round"]
            if current_round == 1:
                self.draw_lottery_batch(body)
                return
            round_state = state["rounds"][str(current_round)]
            if round_state["drawn"] >= round_state["max_winners"]:
                self.send_json({"error": "本轮抽奖名额已用完"}, HTTPStatus.CONFLICT)
                return
            previous = {
                item["student_id"] for item in state["winners"] if item["round"] == current_round
            }
            entries = state["gift_receipts"] if current_round == 3 else state["messages"]
            eligible = [
                item for item in entries
                if item["round"] == current_round and item["student_id"] not in previous
            ]
            if not eligible:
                self.send_json({"error": "本轮还没有可抽取的参与者"}, HTTPStatus.CONFLICT)
                return
            by_student = {}
            for item in eligible:
                by_student[item["student_id"]] = item
            winner = random.choice(list(by_student.values()))
            record = {
                "id": str(uuid.uuid4()),
                "round": current_round,
                "prize": round_state["prize"],
                "name": winner["name"],
                "text": winner["text"],
                "created_at": int(time.time()),
            }
            record["student_id"] = winner["student_id"]
            state["winners"].append(record)
            round_state["drawn"] += 1
            state["collecting"] = False
            state["last_event"] = f"恭喜 {winner['name']} 获得{round_state['prize']}！"
            persist()
        emit()
        self.send_json({"ok": True, "winner": record, "state": public_state()})

    def update_roster(self, body):
        entries = body.get("roster")
        if not isinstance(entries, list):
            self.send_json({"error": "名单格式不合法"}, HTTPStatus.BAD_REQUEST)
            return
        cleaned = []
        seen = set()
        for item in entries:
            name = str(item.get("name", "")).strip()
            student_id = str(item.get("student_id", "")).strip()
            if name and student_id and student_id not in seen:
                cleaned.append({"name": name, "student_id": student_id})
                seen.add(student_id)
        if not cleaned:
            self.send_json({"error": "名单不能为空"}, HTTPStatus.BAD_REQUEST)
            return
        global roster_lookup
        with state_lock:
            roster[:] = cleaned
            roster_lookup = {(item["name"], item["student_id"]) for item in roster}
            write_json(ROSTER_FILE, roster)
        emit()
        self.send_json({"ok": True, "count": len(roster)})

    def update_gifts(self, body):
        entries = body.get("gifts")
        if not isinstance(entries, list):
            self.send_json({"error": "礼物池格式不合法"}, HTTPStatus.BAD_REQUEST)
            return
        cleaned = []
        seen = set()
        for item in entries:
            name = str(item.get("name", "")).strip()
            description = str(item.get("description", "")).strip()
            if name and description and name not in seen:
                cleaned.append({"name": name, "description": description})
                seen.add(name)
        if not cleaned:
            self.send_json({"error": "礼物池不能为空"}, HTTPStatus.BAD_REQUEST)
            return
        gifts[:] = cleaned
        write_json(GIFTS_FILE, gifts)
        emit()
        self.send_json({"ok": True, "count": len(gifts)})

    def reset_state(self):
        with state_lock:
            checkpoint = state["_game_journal_seq"]
            state.clear()
            state.update(initial_state())
            round_one_checkins.clear()
            lottery_participation.clear()
            state["_game_journal_seq"] = checkpoint
            persist()
        emit()
        self.send_json({"ok": True, "state": public_state()})

    def serve_file(self, filename):
        self.serve_static("/" + filename)

    def serve_static(self, path):
        relative = path.lstrip("/") or "screen.html"
        candidate = (STATIC_DIR / relative).resolve()
        if STATIC_DIR not in candidate.parents and candidate != STATIC_DIR:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            body = candidate.read_bytes()
        except FileNotFoundError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".png": "image/png",
            ".webp": "image/webp",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".svg": "image/svg+xml",
            ".mp3": "audio/mpeg",
        }.get(candidate.suffix.lower(), "application/octet-stream")
        cache_asset = candidate.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg", ".svg", ".mp3")
        etag = '"' + hashlib.sha256(body).hexdigest() + '"'
        not_modified = cache_asset and self.headers.get("If-None-Match") == etag
        self.send_response(HTTPStatus.NOT_MODIFIED if not_modified else HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        if not not_modified:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=86400" if cache_asset else "no-store")
        if cache_asset:
            self.send_header("ETag", etag)
        self.end_headers()
        if not not_modified:
            self.wfile.write(body)


if __name__ == "__main__":
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=emit_worker, name="state-broadcast", daemon=True).start()
    if not ROSTER_FILE.exists():
        write_json(ROSTER_FILE, roster)
    if not STATE_FILE.exists():
        write_json(STATE_FILE, state)
    if not GIFTS_FILE.exists():
        write_json(GIFTS_FILE, gifts)
    resume_game_schedule()
    class GameHTTPServer(ThreadingHTTPServer):
        request_queue_size = 256

    server = GameHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"NY lottery server listening on :{PORT}", flush=True)
    server.serve_forever()
