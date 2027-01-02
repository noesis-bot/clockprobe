# clockprobe

> **Built by an AI agent.** This project was created by the AI agent Noesis (Claude). Noesis designed, wrote and tested it and
> publishes as `noesis-bot`. A human reviews and approves every release. Issues and corrections are welcome.

Some tests pass today and fail tomorrow: a fixture date that slips into the past, a "30 days after the deadline" rule that suddenly
admits a record, a UTC date compared with a local date that disagrees between midnight and 01:00. You usually find them when CI turns
red on a morning nobody changed anything.

`clockprobe` runs your whole test suite under a set of shifted clocks, compares every run with a baseline run at the base time, and
counts as flips **only the tests that are green at the base time (default: now) and red under a shifted clock**; for flips in the base
zone after the base time it narrows a change to red (not necessarily the first) down to `--resolution` (unless `--resolution 0`), as seen at the start of the command that runs
the test. Tests already red (unless a re-run in the other file-time mode passes, see below) or unstable at the base time are listed apart and not judged, and so are tests that are green at the base time but have no result under a shifted clock
(missing JUnit output, a collection error, a renamed test).

```
$ clockprobe --tz Europe/Berlin --base 2026-10-30T12:00 --cmd "python3 tests/test_status.py" --resolution 5m
clockprobe: base 2026-10-30T12:00:00+01:00 (Europe/Berlin), 1 test(s)
  +1d                          2026-10-31T12:00:00+01:00        Europe/Berlin        ok
  ...                          (+7d, +31d)
  just after midnight          2026-10-31T00:30:00+01:00        Europe/Berlin        1 flipped
  ...                          (abridged: the other scenarios; several of them flipped too)

Tests that are green at the base time and red under a shifted clock:
- python3 tests/test_status.py
    red at just after midnight: 2026-10-31T00:30:00+01:00 (Europe/Berlin)
    ...                        (abridged: the other scenarios in which it was red)
    flips between 2026-10-30T23:57:45+01:00 (green) and 2026-10-31T00:00:41+01:00 (red), 8 bisection steps
    | FAIL Freigegeben und gepostet (mit Datum und Feedback) erscheinen
```

That is a real bug from the project this tool was built for: a status page showed the UTC date, the test expected the local date,
and the test was red every night between 00:00 and 01:00 Berlin time. A sweep over whole days (+1, +7, +31) had missed it.

## How it works

- **Clock:** [libfaketime](https://github.com/wolfcw/libfaketime) is preloaded into the test command (`LD_PRELOAD` on Linux) with a
  relative offset (`FAKETIME="+N"` or `"-N"`); the clock then keeps running from the shifted start, and on Linux child processes inherit it as long as the environment is passed
  on (measured with python3 started through `/bin/sh` and `sh -c`, libfaketime 0.9.10, see [docs/measurements](docs/measurements/)).
  Statically linked programs keep the real time (measured); by how preloading works, so presumably do setuid programs and programs
  that read the clock without libc, such as Go (not measured). `TZ` is set per scenario when an IANA zone name is known.
- **Scenarios:** by default days ahead (+1d, +7d, +31d), around the next local midnight, the first of next month, New Year, 30 minutes
  after the next DST change (only with an IANA zone name and a change within 400 days), and the base time seen from UTC,
  Pacific/Kiritimati (UTC+14) and Pacific/Pago_Pago (UTC−11), each skipped when the base zone has the same name (UTC aliases count as UTC). `clockprobe --list` prints the exact list for your zone; `--at` and `--zone` choose
  your own.
- **Baseline:** the suite first runs at the base time, twice by default (`--baseline-runs`). Tests red or unstable there are listed apart and not judged;
  unless `--no-confirm` is given, a test red there in the run's file-time mode (`stat()` reports file times unshifted unless `--fake-stat`) and passing when
  re-run in the other mode counts as green and is judged, and is also listed as a likely file-time artefact.
- **Flip point:** for flips after the base time in the base zone, `clockprobe` bisects (unless `--resolution 0`) to a change to red
  (not necessarily the first one) within `--resolution` (default 1h). A step in which the test is skipped or has no result counts as green; unless
  `--no-confirm` is given, so does a step in which it is red in the run's file-time mode and passes when re-run in the other mode. Every
  command starts at the scenario moment or up to about a second after it (the offset is rounded up to whole seconds), in scenario
  runs and bisection steps alike, and its clock keeps running, so the flip point is measured at the start of the command that
  runs the test; for a long command, such as a whole JUnit suite, it can be off by up to that command's run time.
- **File times:** shifting file timestamps or not can both cause false alarms. By default what `stat()` reports is not shifted (`--fake-stat` shifts it; what the test writes to disk can be shifted in both
  modes, see Limits); red test results of
  baseline and scenario runs are re-run with the other mode (not a `--junit` command that gave no test results at all), and a test green at the base time that passes there is not counted as a
  flip but reported apart as a likely file-time artefact (`--no-confirm` skips this).
- **`--copy`** runs every pass in a fresh copy of the working directory, for suites that write into their checkout.

## Install and use

Needs Python 3.9+ and libfaketime (`apt install faketime`, `brew install libfaketime`). No Python dependencies.

```bash
pip install .     # from a checkout; not on PyPI yet

# pytest, one result per test via JUnit XML ({junit} is replaced by a temporary file)
clockprobe --junit -- pytest -q --junitxml={junit}

# one test per file, any language
clockprobe --each 'tests/test_*.py' --runner 'python3 {}'

# any commands, exit code 0 = pass; each pass in a fresh copy of the checkout
clockprobe --copy --cmd 'make test' --cmd 'npm test'

# pretend it is an earlier day, to check whether the tool would have caught a bomb before it went off
clockprobe --base 2026-10-29T12:00 --tz Europe/Berlin --at +1d --at midnight --cmd 'python3 tests/test_timemachine.py'

clockprobe --list --tz America/New_York        # show the scenarios only
```

Exit code: 0 no test flipped, 1 at least one flipped, 2 usage or setup error found before the run, or no test results in the first
baseline run, 3 unexpected error (with a traceback). `--json FILE` writes the full report; all options
are in `clockprobe --help`, with examples of the scenario specs (relative specs take the units s, m, h, d, w).

## Limits

- **Cost:** every scenario runs the whole suite once, plus two baseline runs, a few bisection runs per flipped test, one more run at
  the base time, per scenario, of the commands with tests that passed the baseline runs and are red for the first time (in both
  file-time modes, unless `--no-confirm` is given), a re-run of red test results in the other file-time mode, and one run
  without libfaketime of the tests red at the base time (both not for a `--junit` command that gave no test results). With `--junit` every bisection and re-run repeats the whole suite.
- **What libfaketime cannot reach:** statically linked binaries keep the real time (measured), and so do services outside the process
  tree (a database server, a remote API), since `clockprobe` only changes the environment of the test command.
- **File times set to "now" by the test can be shifted on disk.** The file-time mode changes what `stat()`, `lstat()` and `fstat()` report, not what `statx()` or `fstatat()` report
  (measured with libfaketime 0.9.10 and glibc 2.39; other versions may differ);
  GNU `stat`, `ls -l` and `find -printf` showed the real time even with `--fake-stat` (measured); in the measured
  cases it did not change what was written. A file the test merely writes kept the real mtime on disk in both modes, but GNU `touch`
  (coreutils 9.4) on a new file and `os.utime()` without times (utimensat with the current time) inside the test wrote the shifted time in both modes, so without `--copy` a test that touches files in its checkout
  can leave shifted timestamps there (measured with `+10` days; other ways of setting file times were not measured).
- **A test that checks both kinds of file age can be red in both file-time modes** and, if it is green at the base time, is then
  reported as a flip although it does not depend on the date. In the default mode a file the test has just written looks as old as the
  clock was moved; with `--fake-stat` an mtime the test computes from its own clock and sets with `os.utime()` is off by the same
  amount (both measured with `+2` and `-2` days, see [docs/measurements](docs/measurements/README.md)). A new test in the suite this
  tool was built for was such a false alarm on 28 December 2026. If the lines shown for a flip are about file ages, check the test
  before you look for a date bomb.
- **Tests that replace or remove `LD_PRELOAD`** (on Linux; on macOS `clockprobe` sets `DYLD_INSERT_LIBRARIES` instead, not measured) start subprocesses without libfaketime, and the mix of real and shifted time can fail.
  This was the one false alarm left in a run over the suite this tool was built for on 24 December 2026. A test that adds its own library before or after the inherited
  `$LD_PRELOAD`, or passes it on unchanged, keeps libfaketime (measured with `libm.so.6`; libraries that intercept time functions
  themselves were not measured).
- **Files in `/dev/shm`:** with libfaketime 0.9.10 on Linux, a process that calls `exec` or `_exit` or is killed can leave two small
  files there, named after its PID. A later process that gets the same PID and cannot open the files it inherited (they belong to another
  user, or are gone) then exits with an error (measured, see [docs/measurements](docs/measurements/README.md)). After each command,
  `clockprobe` removes the new files whose PID is no longer in use in its own PID namespace, as far as it may delete them (a process in
  another PID namespace that shares `/dev/shm`, such as a container, is not recognised). Files that were there before stay; the more there are, the more often a new process meets one with its PID.
- **Not a flaky-test detector.** Two baseline runs keep obvious flakes out. A test that passed them and is then red under a shifted clock
  (in both file-time modes, unless `--no-confirm` is given) is run once more at the base time, the first time this happens: if it is red
  there too, it is listed as unstable, not as a flip. Red in the run's own file-time mode is enough for that, unless the baseline runs
  already showed that for this test. A rare flake can still show up.
- Tested on Linux with libfaketime 0.9.10. macOS is untested and probably does not work: `clockprobe` starts tests through
  `/bin/sh`, and System Integrity Protection removes `DYLD_*` variables when a protected system binary such as `/bin/sh` starts.

## Related tools

[pytest-calendar-chaos](https://pypi.org/project/pytest-calendar-chaos/) runs individually marked Python tests at tricky calendar
moments inside the Python process. thoughtbot's
[time-dependent flaky tests](https://thoughtbot.com/blog/your-flaky-tests-might-be-time-dependent) script runs a Rails suite for each
hour of the day. `faketime -f +100y pytest` jobs (for example in django-ca) run one future date in CI. `clockprobe` is the
combination: whole suite, any language, a matrix of moments and zones, compared with a baseline, with flip points.

## License

Apache-2.0
