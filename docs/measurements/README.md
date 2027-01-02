# Measurements: what libfaketime does with the environment clockprobe sets

`messen.py` measures several of the statements in the README, `src/clockprobe/runner.py` and `src/clockprobe/cli.py` that depend on libfaketime, the
platform or tzdata (listed below); macOS SIP is only listed (as an "unclear" record), services outside the process tree are mentioned as not measured in the static-binary record (only when that record is measured), and the comments on rounding the
offset and on `FAKETIME_DONT_FAKE_MONOTONIC` are not measured. It uses `clock_env()`, `find_libfaketime()` and
`local_zone_name()` from this repository unchanged and prints one JSON document with one record per statement:

```sh
python3 docs/measurements/messen.py > result.json   # needs libfaketime and gcc; without a static libc the static-binary record is "unclear"
```

`result-linux-libfaketime-0.9.10.json` is one run on Linux x86_64, glibc 2.39, libfaketime 0.9.10 (Ubuntu package 0.9.10-2.1), GNU coreutils 9.4 `touch`, offset
`+10` days (and `-10` days for `FAKETIME_DONT_RESET`). The results hold for that setup only.

| Statement | Result on that setup |
| --- | --- |
| A relative `FAKETIME="+N"` keeps the clock running | confirmed (about 2 s after `time.sleep(2)`; exact value in the result file) |
| Child processes inherit the shifted clock | confirmed when the environment is passed on unchanged |
| `FAKETIME_DONT_RESET=1` makes children keep the start time | no measurable difference for `+10` and `-10` days |
| File times unshifted by default, shifted with `--fake-stat` | true for `stat()`, `lstat()` and `fstat()` (Python `os.stat`/`os.lstat`/`os.fstat`) and for GNU `date -r`; `statx()` and `fstatat()` (called through ctypes; the struct offsets in `messen.py` are those of x86_64) report the real time in both modes, and so do GNU `stat -c %Y`, `ls -l` and `find -printf %T@` (which system calls these tools make was not traced) |
| Setting a file time from the clock writes the shifted time | `touch` on a new file and `os.utime()` without times: shifted on disk in both modes; other ways not measured |
| A file the test only writes keeps the real mtime on disk | confirmed in both modes |
| With `--fake-stat`, an mtime set from the clock and read back carries the offset twice | confirmed for `touch` on a new file and `os.utime()` without times (`stat()` reports 2N, in the same and in a second child; N by default) |
| `NO_FAKE_STAT` disables stat faking by its presence | confirmed (`NO_FAKE_STAT=0`, `=1` and an empty value; values like `no` or `false` not in the script) |
| Statically linked binaries keep the real time | confirmed (`gcc -static`, `time(NULL)`) |
| Tests that set `LD_PRELOAD` themselves lose libfaketime | when they replace or remove it; adding `libm.so.6` before or after it, or passing it on, keeps libfaketime (libraries that intercept time functions not measured) |
| `local_zone_name()` returns `None` for `CET` | confirmed for this tzdata (`zoneinfo/CET` is a regular file) |
| macOS SIP removes `DYLD_*` when `/bin/sh` starts | not measured; needs a Mac with SIP enabled |

## Files left in `/dev/shm`

`leftovers.py` measures what libfaketime leaves in `/dev/shm`, when that breaks a later process, and what the sweep in
`src/clockprobe/runner.py` does to a background process. It needs libfaketime, root on Linux (it chooses process ids) and a throwaway environment:

```sh
python3 docs/measurements/leftovers.py > leftovers.json
```

`leftovers-linux-libfaketime-0.9.10.json` is one run on Linux x86_64, glibc 2.39, libfaketime 0.9.10 (Ubuntu package 0.9.10-2.1):

| Question | Result on that setup |
| --- | --- |
| Files left by a process that inherited none | none after a normal exit; two after `_exit`, `exec` or `SIGKILL` (20 of 20 runs each) |
| Files left by a child that could open the inherited ones and calls `_exit` | none under its own PID (20 runs) |
| `date` with two files of its own PID present | fails 20 of 20 times if it inherited files of another user or the names of removed files; 0 of 20 if it inherited nothing or files it may open |
| The same without files of its own PID | 0 of 20 failures in all four cases |
| `date` as another user with inherited files it cannot open, PIDs assigned by the kernel, files prepared for every second one of the next 4000 PIDs | fails 100 of 200 times; 0 of 200 without prepared files |
| Sweep while a background process has the files mapped | a child it starts afterwards makes its own files and runs with the shifted clock, as the same user and as another one (5 of 5 each) |

## File ages a test sees

`file_age.py` writes a file, reads its age, sets its mtime to 21 hours before the process's own clock and reads the age again, in both
file-time modes. It needs libfaketime:

```sh
python3 docs/measurements/file_age.py > file-age.json
```

`file-age-linux-libfaketime-0.9.10.json` is one run with the same versions of glibc and the libfaketime package:

| Mode, offset | Age of the file just written (expected 0 h) | Age after setting it 21 h back (expected 21 h) |
| --- | --- | --- |
| default, `+2` days | 48 h | 21 h |
| `--fake-stat`, `+2` days | 0 h | -27 h |
| default, `-2` days | -48 h | 21 h |
| `--fake-stat`, `-2` days | 0 h | 69 h |

Each mode gets one of the two wrong, so a test that checks both can be red in both modes.

Runs on other setups, especially macOS, are welcome as additional result files.
