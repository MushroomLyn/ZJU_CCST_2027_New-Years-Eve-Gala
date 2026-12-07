"""Create an isolated copy of the live application for load testing."""

import json
import os
import shutil
from pathlib import Path

SOURCE = Path(os.environ.get("NY_LOTTERY_SOURCE", "/opt/ny-party-lottery"))
TARGET = Path(os.environ.get("NY_LOTTERY_TEST_ROOT", "/tmp/ny-lottery-loadtest"))
USERS = int(os.environ.get("NY_LOTTERY_TEST_USERS", "800"))

if USERS < 1:
    raise SystemExit("NY_LOTTERY_TEST_USERS must be positive")

if TARGET.exists():
    raise SystemExit(f"Test directory already exists: {TARGET}")

TARGET.mkdir()
source = (SOURCE / "app.py").read_text(encoding="utf-8")
old_bind = 'GameHTTPServer(("0.0.0.0", PORT), Handler)'
new_bind = 'GameHTTPServer(("127.0.0.1", PORT), Handler)'
if source.count(old_bind) != 1:
    raise SystemExit("Could not safely limit test server to loopback")
(TARGET / "app.py").write_text(source.replace(old_bind, new_bind), encoding="utf-8")
shutil.copytree(SOURCE / "static", TARGET / "static")
(TARGET / "data").mkdir()
roster = [
    {"name": f"LoadTest{i:04d}", "student_id": f"LT{i:06d}"}
    for i in range(1, USERS + 1)
]
(TARGET / "data" / "roster.json").write_text(
    json.dumps(roster, ensure_ascii=False), encoding="utf-8"
)
print(f"Created {TARGET} with {len(roster)} synthetic students")
