"""Measure which file age a test sees under a shifted clock when it writes a file and when it sets the file's mtime from the clock.

    python3 docs/measurements/file_age.py > file-age.json
"""
import datetime as dt
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from clockprobe import runner  # noqa: E402

CHILD = """
import json, os, tempfile, time
fd, p = tempfile.mkstemp()
os.write(fd, b"x")
os.close(fd)
written = time.time() - os.stat(p).st_mtime
os.utime(p, (time.time() - 21 * 3600,) * 2)
aged = time.time() - os.stat(p).st_mtime
os.unlink(p)
print(json.dumps({"written_age_h": round(written / 3600, 2), "set_21h_back_age_h": round(aged / 3600, 2)}))
"""

lib = runner.find_libfaketime()
pkg = ""   # only known on Debian-like systems
if shutil.which("dpkg-query"):
    pkg = subprocess.run(["dpkg-query", "-W", "-f", "${Version}", "libfaketime"], capture_output=True, text=True).stdout
out = {"platform": platform.platform(), "libfaketime": lib, "libfaketime_package": pkg or None,
       "expected": {"written_age_h": 0, "set_21h_back_age_h": 21}, "runs": []}
for days in (2, -2):
    for fake_stat in (False, True):
        env = runner.clock_env(dict(os.environ), lib, dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days), None, fake_stat)
        r = subprocess.run([sys.executable, "-c", CHILD], env=env, capture_output=True, text=True, check=True)
        out["runs"].append({"offset_days": days, "fake_stat": fake_stat, **json.loads(r.stdout)})
print(json.dumps(out, indent=2))
