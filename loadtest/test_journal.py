"""Check that accepted game actions survive a restart before the next snapshot."""

import importlib.util
import shutil
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


APP = Path(__file__).resolve().parents[1] / "app.py"


def load_app(path):
    spec = importlib.util.spec_from_file_location("lottery_recovery_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    shutil.copy2(APP, root / "app.py")
    (root / "data").mkdir()
    app = load_app(root / "app.py")
    app.state["mode"] = "game"
    app.state["active_game"] = 2
    game = app.state["games"]["2"]
    game["phase"] = "question"
    game["question_index"] = 0
    game["question_started_at"] = 123456789
    app.persist()

    participant = {"name": "测试同学", "student_id": "T001", "joined_at": 123456789}
    record = {"answer": "测试", "correct": False, "elapsed_ms": 100, "submitted_at": 123456889}
    app.append_game_event("join", 2, game, "T001", participant=participant)
    app.append_game_event("answer", 2, game, "T001", question_index=0, record=record)

    restarted = load_app(root / "app.py")
    restored = restarted.state["games"]["2"]
    assert restored["participants"]["T001"] == participant
    assert restored["answers"]["T001"]["0"] == record
    assert restored["submitted_count"] == 1
    assert restarted.public_state()["game"]["submitted_count"] == 1
    assert "_game_journal_seq" not in restarted.public_state()

    restarted.persist()
    checkpointed = load_app(root / "app.py")
    assert checkpointed.state["games"]["2"]["submitted_count"] == 1
    assert len(checkpointed.state["games"]["2"]["answers"]["T001"]) == 1

    with checkpointed.GAME_JOURNAL_FILE.open("ab") as journal:
        journal.write(b'{"seq":999')
    incomplete = load_app(root / "app.py")
    assert incomplete.state["games"]["2"]["submitted_count"] == 1
    assert incomplete.GAME_JOURNAL_FILE.read_bytes().endswith(b"\n")

    old_sequence = incomplete.state["_game_journal_seq"]
    incomplete.state.clear()
    incomplete.state.update(incomplete.initial_state())
    incomplete.state["_game_journal_seq"] = old_sequence
    incomplete.persist()
    reset = load_app(root / "app.py")
    assert reset.state["games"]["2"]["participants"] == {}
    assert reset.state["_game_journal_seq"] == old_sequence

    scheduled = []

    class CapturedTimer:
        def __init__(self, delay, callback):
            self.delay = delay
            self.callback = callback
            scheduled.append(self)

        def start(self):
            pass

    with patch.object(reset.threading, "Timer", CapturedTimer):
        reset.state["mode"] = "game"
        reset.state["active_game"] = 2
        game = reset.state["games"]["2"]
        game["phase"] = "question"
        game["question_index"] = 0
        game["question_started_at"] = int(time.time() * 1000)
        reset.resume_game_schedule()
        assert 14 <= scheduled[0].delay <= 15
        assert reset.public_state()["game"]["question"]["duration"] == 15
        scheduled.pop(0).callback()
        assert game["phase"] == "reveal"
        assert 9 <= scheduled[0].delay <= 10.1
        revealed = reset.public_state()["game"]["question"]
        assert revealed["answer"] == "D" and len(revealed["options"]) == 4

        restarted_reveal = load_app(root / "app.py")
        recovery_schedule = []
        with patch.object(restarted_reveal, "schedule_game_advance", lambda *args: recovery_schedule.append(args)):
            restarted_reveal.resume_game_schedule()
        assert recovery_schedule == [(2, 0, "reveal", game["reveal_started_at"],
                                      game["reveal_started_at"] + 10000)]

        scheduled.pop(0).callback()
        assert game["phase"] == "question" and game["question_index"] == 1
        assert 14 <= scheduled[0].delay <= 15
        assert "answer" not in reset.public_state()["game"]["question"]
        scheduled.clear()

        game["phase"] = "question"
        game["question_index"] = 9
        game["question_started_at"] = int(time.time() * 1000)
        reset.resume_game_schedule()
        scheduled.pop(0).callback()
        assert game["phase"] == "reveal"
        scheduled.pop(0).callback()
        assert game["phase"] == "finished"
        finished = load_app(root / "app.py").public_state()["game"]
        assert finished["phase"] == "finished" and finished["question_index"] == 9
        assert finished["question"]["answer"] == reset.GAME_QUESTIONS["2"][-1]["answer"]
        assert not scheduled

print("Journal recovery and ten-second lyric answer reveal checks passed")
