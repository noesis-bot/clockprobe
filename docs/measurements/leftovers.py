"""Measure what libfaketime leaves in /dev/shm, when that breaks later processes, and what clockprobe's sweep does to a process that is
still running. Linux only; run as root in a throwaway environment (it sets process ids through ns_last_pid and removes the files it made).

    python3 docs/measurements/leftovers.py > leftovers.json
"""
import datetime as dt
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from clockprobe import runner  # noqa: E402

LIB = runner.find_libfaketime()
NOBODY = dict(user=65534, group=65534, extra_groups=[])
N = 20
PY = sys.executable


def names(pid):
    return [f"/dev/shm/sem.faketime_sem_{pid}", f"/dev/shm/faketime_shm_{pid}"]


def left(pid):
    return sum(os.path.exists(p) for p in names(pid))


def drop(*pids):
    for pid in pids:
        for p in names(pid):
            if os.path.exists(p):
                os.unlink(p)


def env(**more):
    e = {k: v for k, v in os.environ.items() if not k.startswith("FAKETIME")}
    return dict(runner.clock_env(e, LIB, dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=10), "UTC"), **more)


def start(cmd, pid=None, other_user=False, **more):
    if pid:
        Path("/proc/sys/kernel/ns_last_pid").write_text(str(pid - 1))
    return subprocess.Popen(cmd, env=env(**more), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **(NOBODY if other_user else {}))


def endings():
    """Files named after a process that libfaketime entered first, by how the process ended."""
    ways = {
        "normal exit": "pass",
        "_exit": "import os; os._exit(0)",
        "exec": "import os; os.execv('/bin/true', ['true'])",
        "SIGKILL": "import os, signal; os.kill(os.getpid(), signal.SIGKILL)",
    }
    out = {}
    for way, code in ways.items():
        counts = []
        for _ in range(N):
            p = start([PY, "-c", code])
            p.communicate()
            counts.append(left(p.pid))
            drop(p.pid)
        out[way] = {"runs": N, "files_left_per_run": sorted(set(counts))}
    # A child that can open the files it inherited makes none of its own.
    code = "import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', 'import os; os._exit(0)']); p.wait(); print(p.pid)"
    counts = []
    for _ in range(N):
        p = start([PY, "-c", code])
        counts.append(left(int(p.communicate()[0])))
    out["_exit in a child with inherited files"] = {"runs": N, "files_left_per_run": sorted(set(counts))}
    return out


def collisions():
    """Exit code of `date` started with a chosen process id, by what it inherits and whether two files with its own id already exist."""
    out = []
    for inherits in ("nothing", "files it may open", "files of another user", "names of removed files"):
        for own in (False, True):
            n = failed = 0
            message = ""
            for i in range(N):
                a, b = 29000 + 20 * i, 29010 + 20 * i
                other = inherits == "files of another user"
                more = {}
                if inherits != "nothing":
                    p = start([PY, "-c", "import os; os._exit(0)"], pid=a)
                    p.communicate()
                    if p.pid != a or left(a) != 2:
                        drop(p.pid)
                        continue
                    more["FAKETIME_SHARED"] = f"/faketime_sem_{a} /faketime_shm_{a}"
                    if inherits == "names of removed files":
                        drop(a)
                if own:
                    p = start([PY, "-c", "import os; os._exit(0)"], pid=b, other_user=other)
                    p.communicate()
                    if p.pid != b or left(b) != 2:
                        drop(a, p.pid)
                        continue
                p = start(["/usr/bin/date"], pid=b, other_user=other, **more)
                text = p.communicate()[0]
                drop(a, b, p.pid)
                if p.pid != b:
                    continue
                n += 1
                if p.returncode:
                    failed += 1
                    message = text.strip().splitlines()[0]
            out.append({"inherits": inherits, "two_files_with_its_own_pid": own, "runs": n, "failed": failed, "message": message})
    return out


def by_chance():
    """`date` run as another user with inherited files it cannot open, process ids assigned by the kernel, while files exist for every
    second one of the next 4000 ids (empty files with libfaketime's names)."""
    out = []
    for prepared in (False, True):
        failed = 0
        p = start([PY, "-c", "import os; os._exit(0)"])
        p.communicate()
        here = p.pid
        pids = range(here + 2, here + 4002, 2) if prepared else ()
        for pid in pids:
            for name in names(pid):
                Path(name).touch()
        for _ in range(200):
            q = start(["/usr/bin/date"], other_user=True, FAKETIME_SHARED=f"/faketime_sem_{here} /faketime_shm_{here}")
            q.communicate()
            failed += q.returncode != 0
            if q.pid not in pids:
                drop(q.pid)
        drop(here, *pids)
        out.append({"files_for_every_second_pid": prepared, "runs": 200, "failed": failed})
    return out


WORKER = """
import json, os, subprocess, sys, time
res, user = sys.argv[1:]
shm = os.environ["FAKETIME_SHARED"].split()[1]
json.dump({"uses_inherited": shm in open("/proc/self/maps").read()}, open(res + ".tmp", "w"))
os.rename(res + ".tmp", res + ".ready")
while not os.path.exists(res + ".go"):
    time.sleep(0.05)
kw = dict(user=65534, group=65534, extra_groups=[]) if user == "other user" else {}
code = "import os, time; print(time.time(), os.path.exists(f'/dev/shm/faketime_shm_{os.getpid()}'))"
r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, **kw)
json.dump({"rc": r.returncode, "child": r.stdout.split()}, open(res + ".tmp", "w"))
os.rename(res + ".tmp", res)
"""
STARTER = """
import os, subprocess, sys
kw = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)
subprocess.Popen([sys.executable, "-c", os.environ["WORKER"], *sys.argv[1:]], start_new_session=True, **kw)
os._exit(0)
"""


def background():
    """A command ends and leaves a background process running that has its files mapped; the sweep removes them; the background process
    then starts a child. Does the child run, with the shifted clock, and does it make files of its own?"""
    def wait(path):
        end = time.time() + 20
        while not os.path.exists(path) and time.time() < end:
            time.sleep(0.05)
        return json.loads(Path(path).read_text()) if os.path.exists(path) else {}

    out = []
    for user in ("same user", "other user"):
        for sweep in (False, True):
            ok = removed = mapped = own = 0
            for _ in range(5):
                with tempfile.TemporaryDirectory() as d:
                    res = os.path.join(d, "r")
                    before = runner.shm_files()
                    p = start([PY, "-c", STARTER, res, user], WORKER=WORKER)
                    p.communicate()
                    mapped += bool(wait(res + ".ready").get("uses_inherited"))
                    removed += runner.sweep_shm(before) if sweep else 0
                    Path(res + ".go").touch()
                    r = wait(res)
                    clock, made = r["child"] if r.get("rc") == 0 else ("0", "False")
                    ok += abs(float(clock) - time.time() - 10 * 86400) < 60
                    own += made == "True"
                    time.sleep(0.2)
                    for name in runner.shm_files() - before:
                        os.unlink(os.path.join("/dev/shm", name))
            out.append({"child_runs_as": user, "swept_while_running": sweep, "runs": 5, "background_process_had_them_mapped": mapped, "files_removed": removed,
                        "child_ok_and_shifted": ok, "child_made_its_own": own})
    return out


if __name__ == "__main__":
    if os.geteuid() or not LIB or platform.system() != "Linux":
        sys.exit("needs root, Linux and libfaketime")
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    pkg = ""   # only known on Debian-like systems
    if shutil.which("dpkg-query"):
        pkg = subprocess.run(["dpkg-query", "-W", "-f", "${Version}", "libfaketime"], capture_output=True, text=True).stdout
    print(json.dumps({"system": platform.platform(), "libfaketime_package": pkg or None, "date_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                      "endings": endings(), "collisions": collisions(), "by_chance": by_chance(),
                      "background": background()}, indent=1))
