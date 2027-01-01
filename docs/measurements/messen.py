#!/usr/bin/env python3
"""Measure what libfaketime actually does with the environment clockprobe sets.

Measures several README and code-comment statements that depend on libfaketime, the platform or tzdata (one record each);
macOS/SIP is only listed (as an "unclear" record), services outside the process tree are only mentioned as not measured, the rounding and FAKETIME_DONT_FAKE_MONOTONIC comments are not
measured. It uses `clock_env()`,
`find_libfaketime()` and `local_zone_name()` from this repository unchanged, so it measures the environment clockprobe builds
(without `TZ`, which does not affect the epoch times measured here; three records change one variable on purpose: FAKETIME_DONT_RESET, NO_FAKE_STAT, and LD_PRELOAD inside the test command).

Usage: python3 docs/measurements/messen.py   (needs libfaketime and gcc; without a static libc the
static-binary record is "unclear"). Prints one JSON document with one
record per statement.
Results hold for the platform, libfaketime library and package version ("unknown" if no package manager knows the file;
note it by hand then) and offset recorded in the output, nothing more.
"""
import datetime as dt, json, os, platform, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "src"))
from clockprobe.runner import clock_env, find_libfaketime  # noqa: E402
from clockprobe.cli import local_zone_name  # noqa: E402

UTC = dt.timezone.utc
DAYS = 10
LIB = find_libfaketime()
if not LIB:
    sys.exit("libfaketime not found")


def env_for(fake_stat=False, dont_reset=True, days=DAYS):
    e = clock_env(dict(os.environ), LIB, dt.datetime.now(UTC) + dt.timedelta(days=days), None, fake_stat=fake_stat)
    if not dont_reset:
        e.pop("FAKETIME_DONT_RESET", None)
    return e


def sh(cmd, env, timeout=60):
    p = subprocess.run(cmd, shell=True, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)
    return p.returncode, p.stdout.strip()


def offset(t):
    """Offset of an epoch time against the real clock now, in days."""
    return round((float(t) - time.time()) / 86400, 3)


PY = shutil.which("python3")
TOUCH = subprocess.run(["touch", "--version"], capture_output=True, text=True).stdout.splitlines()[:1]
def lib_version():
    """Package version of libfaketime if a package manager knows the library file, else "unknown" (note it by hand then)."""
    for cmd in (["dpkg-query", "-S", LIB], ["rpm", "-qf", LIB]):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if p.returncode == 0 and p.stdout.strip():
            pkg = p.stdout.split(":")[0].strip() if cmd[0] == "dpkg-query" else p.stdout.strip()
            if cmd[0] == "dpkg-query":
                v = subprocess.run(["dpkg-query", "-W", "-f", "${Version}", pkg], capture_output=True, text=True).stdout.strip()
                return f"{pkg} {v}".strip()
            return pkg
    return "unknown"


res_all = {"libfaketime": LIB, "libfaketime_package": lib_version(), "offset_days": DAYS, "platform": platform.platform(), "touch": TOUCH[0] if TOUCH else "unknown", "time": dt.datetime.now(UTC).isoformat(timespec="seconds"),
           "measurements": []}


def record(statement, verdict, evidence):
    res_all["measurements"].append({"statement": statement, "verdict": verdict, "evidence": evidence})


# A relative offset keeps the clock running
rc, out = sh(f"{PY} -c 'import time;a=time.time();time.sleep(2);b=time.time();print(a,b)'", env_for())
a, b = map(float, out.split())
run = b - a
record("a relative FAKETIME offset keeps the clock running",
       "confirmed" if 1.8 <= run <= 3.0 and abs(offset(a) - DAYS) < 0.01 else "refuted",
       f"process sees an offset of {offset(a)} days; time.sleep(2) moves the faked clock by {run:.3f} s")

# Child processes inherit the running clock; FAKETIME_DONT_RESET with a positive and a negative offset
r = {}
for days in (DAYS, -DAYS):
    for dont_reset in (True, False):
        cmd = (f"{PY} -c 'import time;print(time.time())'; sleep 2; "
               f"sh -c \"{PY} -c 'import time;print(time.time())'\"")
        rc, out = sh(cmd, env_for(dont_reset=dont_reset, days=days))
        t1, t2 = map(float, out.split())
        r[(days, dont_reset)] = (round(t2 - t1, 3), offset(t1), offset(t2))
r20 = r[(DAYS, True)]
record("child processes inherit the shifted, running clock",
       "confirmed" if abs(r20[2] - DAYS) < 0.01 and 1.8 <= r20[0] <= 3.5 else "refuted",
       f"grandchild started 2 s later (through /bin/sh and sh -c, environment passed on unchanged): offset {r20[2]} days, "
       f"{r20[0]:.3f} s after the first process")
same = all(abs(r[(t, True)][0] - r[(t, False)][0]) < 0.5 and abs(r[(t, True)][2] - r[(t, False)][2]) < 0.01 for t in (DAYS, -DAYS))
record("FAKETIME_DONT_RESET=1 makes child processes keep the start time instead of resetting it",
       "no measurable effect for '+N' and '-N'" if same else "has an effect",
       "; ".join(f"offset {t:+d} d, DONT_RESET={'1' if d else 'unset'}: gap {v[0]} s, grandchild offset {v[2]} d"
                 for (t, d), v in r.items()))

# File times: stat() in the child on (a) a file the child creates with open/write and (b) one the parent created with the real
# time; plus what is written to disk when the child sets a file time from the clock: (c) `touch` on a new file and (d) os.utime()
# without times (utimensat with the current time) on a file the parent created.
tmp = tempfile.mkdtemp(prefix="cp-stat-")
res = {}
for fake_stat in (False, True):
    fw, fp, ft, fu = (os.path.join(tmp, f"{k}{int(fake_stat)}") for k in "wptu")
    open(fp, "w").write("x")
    open(fu, "w").write("x")
    code = f"open('{fw}','w').write('x');import os;print(os.stat('{fw}').st_mtime, os.stat('{fp}').st_mtime);os.utime('{fu}')"
    rc, out = sh(f"{PY} -c \"{code}\"; touch {ft}", env_for(fake_stat=fake_stat))
    mw, mp = map(float, out.split())
    res[fake_stat] = (offset(mw), offset(mp), offset(os.stat(ft).st_mtime), offset(os.stat(fu).st_mtime), offset(os.stat(fw).st_mtime))
ok = all(abs(x) < 0.01 for x in res[False][:2]) and all(abs(x - DAYS) < 0.01 for x in res[True][:2])
record("file timestamps are not shifted by default (NO_FAKE_STAT=1), shifted with --fake-stat",
       "confirmed for reading with stat()" if ok else "refuted",
       f"stat() in the child, file written by the child / created by the parent: default (NO_FAKE_STAT=1) "
       f"{res[False][0]} / {res[False][1]} days, with --fake-stat {res[True][0]} / {res[True][1]} days.")
w_ok = all(abs(res[m][k] - DAYS) < 0.01 for m in (False, True) for k in (2, 3))
plain_ok = all(abs(res[m][4]) < 0.01 for m in (False, True))
record("a file the test only writes (open/write) keeps the real mtime on disk in both file-time modes",
       "confirmed" if plain_ok else "refuted",
       f"real mtime offset on disk (read by the parent without libfaketime) of the file the child wrote: {res[False][4]} days by default, "
       f"{res[True][4]} days with --fake-stat")
record("setting a file time from the clock in the test writes the shifted time to disk in both file-time modes",
       "confirmed for touch on a new file and os.utime() without times" if w_ok else "refuted",
       f"real mtime offset on disk (read by the parent without libfaketime): `touch` on a new file {res[False][2]} days by default, "
       f"{res[True][2]} days with --fake-stat; os.utime(path) {res[False][3]} / {res[True][3]} days. Other ways of setting file "
       "times (explicit times, touch on an existing file, other tools) were not measured.")

# Which ways of reading file times --fake-stat shifts: the file the parent created with the real time, read in the child through
# stat(), lstat(), fstat() (Python), statx() and fstatat() (glibc, via ctypes) and the tools GNU coreutils/findutils offer.
STATX = ("import ctypes,sys;l=ctypes.CDLL(None);b=ctypes.create_string_buffer(256);"
         "r=l.statx(-100,sys.argv[1].encode(),0,0x40,b);"
         "print(int.from_bytes(b.raw[0x70:0x78],'little',signed=True)+int.from_bytes(b.raw[0x78:0x7c],'little')/1e9 if r==0 else 'err')")
FSTATAT = ("import ctypes,sys;l=ctypes.CDLL(None);b=ctypes.create_string_buffer(256);"
           "r=l.fstatat(-100,sys.argv[1].encode(),b,0);"
           "print(int.from_bytes(b.raw[88:96],'little',signed=True)+int.from_bytes(b.raw[96:104],'little')/1e9 if r==0 else 'err')")
fr = os.path.join(tmp, "readers")
open(fr, "w").write("x")
readers = {
    "os.stat": [PY, "-c", "import os,sys;print(os.stat(sys.argv[1]).st_mtime)", fr],
    "os.lstat": [PY, "-c", "import os,sys;print(os.lstat(sys.argv[1]).st_mtime)", fr],
    "os.fstat": [PY, "-c", "import os,sys;print(os.fstat(os.open(sys.argv[1],os.O_RDONLY)).st_mtime)", fr],
    "statx()": [PY, "-c", STATX, fr],
    "fstatat()": [PY, "-c", FSTATAT, fr],
    "stat -c %Y": ["stat", "-c", "%Y", fr],
    "ls --time-style=+%s": ["sh", "-c", 'ls -l --time-style=+%s "$1" | cut -d" " -f6', "sh", fr],
    "find -printf %T@": ["find", fr, "-printf", "%T@\n"],
    "date -r": ["date", "-r", fr, "+%s"],
}
rd = {}
for name, argv in readers.items():
    vals = []
    for fake_stat in (False, True):
        p = subprocess.run(argv, env=env_for(fake_stat=fake_stat), capture_output=True, text=True, timeout=60)
        try:
            vals.append(offset(float(p.stdout.split()[-1])))
        except (ValueError, IndexError):
            vals.append(None)
    rd[name] = vals
shifted = [k for k, v in rd.items() if v[1] is not None and abs(v[1] - DAYS) < 0.01]
real = [k for k, v in rd.items() if v[1] is not None and abs(v[1]) < 0.01]
default_real = all(v[0] is not None and abs(v[0]) < 0.01 for v in rd.values())
record("--fake-stat shifts file times only for some ways of reading them",
       ("confirmed: shifted for " + ", ".join(shifted) + "; real time for " + ", ".join(real)) if default_real and shifted and real
       else "unclear",
       "offset in days of a file the parent created, read in the child (default / --fake-stat): "
       + "; ".join(f"{k} {v[0]} / {v[1]}" for k, v in rd.items())
       + ". Other ways (other languages' runtimes, raw system calls) were not measured.")

# With --fake-stat, an mtime set from the clock and read back with stat() carries the offset twice: the child writes now+N to disk
# and stat() adds N again. Read back in the same child and in a second child; the default mode for comparison.
rb = {}
for fake_stat in (False, True):
    ft2, fu2 = (os.path.join(tmp, f"rb-{k}{int(fake_stat)}") for k in "tu")
    open(fu2, "w").write("x")
    e = env_for(fake_stat=fake_stat)
    rc, out = sh(f"touch {ft2} && {PY} -c \"import os;os.utime('{fu2}');print(os.stat('{ft2}').st_mtime, os.stat('{fu2}').st_mtime)\"", e)
    same_t, same_u = map(float, out.split())
    rc, out = sh(f"{PY} -c \"import os;print(os.stat('{ft2}').st_mtime, os.stat('{fu2}').st_mtime)\"", e)
    second_t, second_u = map(float, out.split())
    rb[fake_stat] = tuple(offset(x) for x in (same_t, same_u, second_t, second_u))
twice_ok = all(abs(x - 2 * DAYS) < 0.01 for x in rb[True]) and all(abs(x - DAYS) < 0.01 for x in rb[False])
record("with --fake-stat, an mtime set from the clock and read back carries the offset twice",
       "confirmed for touch on a new file and os.utime() without times" if twice_ok else "refuted",
       f"stat() offset in days, touch / os.utime(), same child then second child: with --fake-stat {rb[True][0]} / {rb[True][1]}, "
       f"{rb[True][2]} / {rb[True][3]}; default (NO_FAKE_STAT=1) {rb[False][0]} / {rb[False][1]}, {rb[False][2]} / {rb[False][3]}")

# NO_FAKE_STAT disables stat faking by its presence (=0 and an empty value included)
f0 = os.path.join(tmp, "n0")
open(f0, "w").write("x")
read_f0 = f"{PY} -c \"import os;print(os.stat('{f0}').st_mtime)\""
nfs = {}
for label, value in (("unset", None), ("empty", ""), ("0", "0"), ("1", "1")):
    e0 = env_for(fake_stat=True)
    if value is not None:
        e0["NO_FAKE_STAT"] = value
    nfs[label] = offset(sh(read_f0, e0)[1])
record("NO_FAKE_STAT disables stat faking by its presence, so --fake-stat removes it rather than setting it to 0",
       "confirmed" if abs(nfs["unset"] - DAYS) < 0.01 and all(abs(nfs[k]) < 0.01 for k in ("empty", "0", "1")) else "refuted",
       "stat() in the child on a file of the parent, offset in days by value of NO_FAKE_STAT: "
       + ", ".join(f"{k} {v}" for k, v in nfs.items()))

# Statically linked programs
src = os.path.join(tmp, "t.c")
open(src, "w").write('#include <stdio.h>\n#include <time.h>\nint main(){printf("%ld\\n",(long)time(NULL));return 0;}\n')
stat_bin, dyn_bin = os.path.join(tmp, "t_static"), os.path.join(tmp, "t_dyn")
c1 = subprocess.run(["gcc", "-static", "-O0", "-o", stat_bin, src], capture_output=True, text=True)
c2 = subprocess.run(["gcc", "-O0", "-o", dyn_bin, src], capture_output=True, text=True)
if c1.returncode == 0 and c2.returncode == 0:
    _, o_s = sh(stat_bin, env_for())
    _, o_d = sh(dyn_bin, env_for())
    ok = abs(offset(o_s)) < 0.01 and abs(offset(o_d) - DAYS) < 0.01
    record("statically linked binaries keep the real time", "confirmed" if ok else "refuted",
           f"same C program (time(NULL)): static offset {offset(o_s)} days, dynamic {offset(o_d)} days. "
           "Services outside the process tree were not measured.")
else:
    record("statically linked binaries keep the real time", "unclear", "gcc -static failed: " + c1.stderr[-200:])

# A test that sets LD_PRELOAD itself: removed, replaced, own library before/after, passed on unchanged
var = "DYLD_INSERT_LIBRARIES" if platform.system() == "Darwin" else "LD_PRELOAD"
own = subprocess.run([PY, "-c", "import ctypes.util;print(ctypes.util.find_library('m') or '')"],
                     capture_output=True, text=True).stdout.strip()
own_path = next((p for p in (f"/lib/x86_64-linux-gnu/{own}", f"/usr/lib/x86_64-linux-gnu/{own}", f"/lib/aarch64-linux-gnu/{own}")
                 if own and os.path.exists(p)), "")
now = f"{PY} -c 'import time;print(time.time())'"
cases = {
    "removed": f"env -u {var} {now}",
    "replaced": f"{var}={own_path} {now}",
    "own before": f"{var}=\"{own_path}:${var}\" {now}",
    "own after": f"{var}=\"${var}:{own_path}\" {now}",
    "unchanged": f"{var}=\"${var}\" {now}",
}
v32 = {k: offset(sh(c, env_for())[1].splitlines()[-1]) for k, c in cases.items()}
ok = (abs(v32["removed"]) < 0.01 and abs(v32["replaced"]) < 0.01
      and all(abs(v32[k] - DAYS) < 0.01 for k in ("own before", "own after", "unchanged")))
if not own_path:
    verdict32 = "unclear (no own library found)"
elif ok:
    verdict32 = "confirmed when the test replaces or removes LD_PRELOAD; an added library that does not intercept time functions keeps it"
else:
    verdict32 = "different from expected, see evidence"
record("tests that set LD_PRELOAD themselves start subprocesses without libfaketime", verdict32,
       f"own library {own_path}; child offset in days: " + ", ".join(f"{k} {x}" for k, x in v32.items()))

# local_zone_name() for names without a slash
zi = "/usr/share/zoneinfo"
lines = []
for name in ("CET", "EST", "Europe/Berlin", "UTC"):
    p = os.path.join(zi, name)
    if not os.path.exists(p):
        lines.append(f"{name}: missing")
        continue
    link = os.path.join(tmp, "lt-" + name.replace("/", "_"))
    os.symlink(p, link)
    lines.append(f"{name}: realpath {os.path.realpath(p).replace(zi + '/', '')} -> local_zone_name {local_zone_name(link)!r}")
cet_link = os.path.islink(os.path.join(zi, "CET"))
cet_res = local_zone_name(os.path.join(tmp, "lt-CET")) if os.path.exists(os.path.join(tmp, "lt-CET")) else "missing"
record("local_zone_name() returns None for names without a slash other than UTC, such as CET",
       "confirmed (this tzdata)" if cet_res is None else f"refuted (this tzdata: {cet_res!r})",
       "; ".join(lines) + f". zoneinfo/CET is {'a symlink' if cet_link else 'a regular file'}; other tzdata packages not measured")

# System Integrity Protection
record("System Integrity Protection removes DYLD_* variables when a protected system binary such as /bin/sh starts",
       "unclear (not measurable here)", f"needs macOS with SIP enabled; this run was on {platform.system()}")

shutil.rmtree(tmp, ignore_errors=True)
print(json.dumps(res_all, ensure_ascii=False, indent=1))
