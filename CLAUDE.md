# lunabsd-installer: LunaBSD's graphical installer

Part of LunaBSD; the project's rules and facts are in lunabsd-setup's
CLAUDE.md (../lunabsd-setup/CLAUDE.md next to this checkout). The ones that
matter most here:

- **One installer backend.** This program only asks questions and shows
  progress; `install.sh --probe` tells it the facts and
  `install.sh --config FILE --yes` does the work. Never reimplement a disk,
  boot or encryption decision in Python or QML; extend `--probe` in
  lunabsd-setup instead. Validation in `backend.py` mirrors `install.sh`
  (tests/installer-test.py reads install.sh to check it).
- It is the `installer/` of the LunaBSD tree: `backend.REPO` is the tree
  (`install.sh`, `distro.conf`, `lib/wizard.sh`, `branding/`), `backend.INSTALLER`
  this program. `LUNABSD_TREE=DIR` names the tree when running from a checkout.
- The interfaces with lunabsd-setup have no version number and are kept in
  step by the tests: the `--probe` line format (with the `busy` and `stale`
  lines), the answers file (`ANSWER_KEYS` = the variables install.sh reads),
  the progress lines (`==== title ====`), the stage list, the
  `WIZ_LANGS`/`WIZ_LAYOUTS` tables in lib/wizard.sh, the run protocol below,
  and `/var/run/luna-live/{session,reason}` (lunabsd-iso).
- **The installation is not part of the window.** `startInstall` writes
  `answers.conf` (0600, in a `mkdtemp` folder) and starts
  `doas /usr/sbin/daemon -f /usr/bin/env NO_COLOR=1 /bin/sh install.sh --config FILE
  --yes --consume-config --run-id NONCE` (no doas as root). install.sh then keeps
  the state directory `${FBS_STATE_DIR:-/var/run/luna-install}` (the same default on
  both sides: doas may hand install.sh a clean environment) and a timer in `app.py` reads it
  every 0.5 s (`backend.RunDir`; `demo.DemoRun` has the same methods, so the demo
  runs the same code):
  `status` (key=value: `run` = the nonce, `pid`, `state` running|stopping|done|failed|stopped,
  `mode`, `disk`, `exit`, `cleanup` complete|partial|erased|none, `left`, `cleaning` stop|failure while
  it removes what it made: the page says "Stopping" or "Cleaning up"), `out` (all it prints, followed
  from byte 0; lines are split on `\n` only), `result` (the final message), `refused.NONCE`
  (one line, another run holds the lock; exit 75: the message is shown and the window follows the
  running one). Nothing shows up within 10 s: "did not start" with the end of
  `/tmp/freebsd-install.log` (only if the log is newer than the start: else it is an earlier run's).
  A run that finished while no window was open (`--status` says `ended RUN done`) opens the window
  on its last page (the Secure Boot code is there), unless `~/.cache/luna-installer/shown-run`
  names that run (written whenever a window shows a run's end). Liveness is `os.kill(pid, 0)` (PermissionError = alive); a
  running status with a dead pid is a crash. A run is finished only when its state is final
  and its process gone. The temp folder goes as soon as install.sh deleted the answers
  (`--consume-config`), and on refusal, failure, finish and exit.
  Other commands (all via doas): `install.sh --status` before the probe (`idle`, `busy PID RUN`,
  `ended RUN STATE EXIT`, `crashed RUN`; an install.sh that does not know it counts as idle),
  `--stop` (prints `stopped`, `not running` or `still running`; after `still running` the page
  offers Stop again although the status says stopping), `--cleanup DISK` (lines `removed PART
  BYTES`, `kept PART WHY`; nothing at all: nothing was left), and `--probe`, which says only
  `busy PID RUN` while a run holds the lock (`busy` with both empty when the lock is not an
  installation's, e.g. a clean-up: then the probe is tried again, nothing is followed), and lists `stale DISK PART BYTES LABEL KIND` (unfinished, empty, unknown). While an
  installation runs, nothing may end the program: closing the window, Escape, "Try",
  Restart and Power off open "Stop the installation?" (Main.qml `askStop`, Python `stopAsked`).
  SIGTERM/SIGHUP (the session ends) leave as a normal end does (`app.exit`, not `quit`, which the
  window would refuse); the installation goes on by itself.
- **Test hooks** (never set in use): `LUNA_NO_DOAS=1` (no doas; install.sh is started in the
  background by `sh` instead of `daemon`, which is FreeBSD's; no keyboard change, no shutdown),
  `LUNA_INSTALL_LOG` (the log file), `FBS_STATE_DIR`. `LUNA_DEMO=SITUATION` (see
  `demo.SCENARIOS`: nodisk, nonus-encrypt, mok, fail, stop, offline, slow-probe, stale) with
  `--demo`; `--screenshots` shows each of them.
- **The network page notices by itself.** A probe's `net` answer counts only if no check
  finished since the probe started (a sequence number, `_netSeq`); a check asked for while
  one runs is queued once, not dropped; after Wi-Fi connected, the program looks every
  3 s for 45 s, and the page every 5 s while offline. `luna-wifi connect` exits 0 only when the
  Wi-Fi has an address (not 169.254.x.x), a default route and a name server.
- **No `pyqtSlot(..., result=...)` in `Installer`, ever.** FreeBSD's
  `py312-qt6-pyqt` 6.11.0 with Qt 6.11.2 or newer registers every slot with a
  `result` as returning void, so QML gets `undefined` from it (an ABI change in
  Qt's private `QMetaMethodBuilder`, of which PyQt6 6.11.0 carries an older
  copy). What
  still works: properties, signals with arguments and slot parameters. So
  Python gives QML data as properties (constant ones, or `notify=` ones
  computed when the probe or the installation ends) and signals; the one
  question that needs an argument goes through the void slot
  `evaluate(name, args, out)`, answered in `out.json` and read by `app.ask()`
  in Main.qml (`app.ask("checkUsername", app.username)`; null when it cannot
  answer, so every use needs a fallback: `|| ""`, `=== false`). The names QML
  may ask are the whitelist `Installer._checks`; tests/installer-test.py checks
  that nothing returns a value, that every `installer.X` in the QML exists,
  and that the whitelist and the `app.ask("...")` names agree. `main()` prints
  a line to stderr when the slot results of this PyQt6/Qt pair are void. Never
  log what is asked: it can be a password.
- Every slot has `@guarded` under `@pyqtSlot` (an error becomes a notice, not
  an abort), and the page follows `installer.installState`
  (idle, running, stopping, done, failed), never a return value.
- User-facing text is for non-experts: plain words, say what to do next.

```sh
python3 tests/installer-test.py   # needs ../lunabsd-setup (or LUNABSD_TREE)
python3 tests/behaviour-test.py   # the real window, off screen, against a stand-in install.sh (needs PyQt6)
sh tests/luna-wifi-test.sh        # luna-wifi connect vs a stand-in wpa_supplicant (needs ../lunabsd-setup or FBS_LIB)
QT_QPA_PLATFORM=offscreen python3 installer/luna-installer --screenshots DIR   # (in a composed tree) every page and situation
```

Run the Python tests and `--screenshots` with the newest PyQt6 and with
`PyQt6==6.11.0 PyQt6-Qt6==6.11.2` (CI does): the second pair is the closest to FreeBSD's
(it does not show the slot-result bug: that build is made by another compiler). Only the ISO
has FreeBSD's own packages.
