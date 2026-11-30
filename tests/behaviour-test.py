#!/usr/bin/env python3
"""Behaviour tests of the graphical installer: the real Main.qml in a window
that is not shown (QT_QPA_PLATFORM=offscreen), driven the way a person would
(buttons clicked, the window closed), against a stand-in install.sh that
follows the run protocol (state directory: status, out, result, refused.NONCE;
--status, --probe, --stop, --cleanup) and does nothing else.

    python3 tests/behaviour-test.py

Each test runs in a program of its own (a fresh Qt, fresh settings, nothing left
over), and fails on any QML warning. It needs PyQt6 and a LunaBSD tree for
distro.conf and lib/wizard.sh (LUNABSD_TREE, or lunabsd-setup next to this
checkout); no real install.sh runs, nothing is installed, no doas is used
(LUNA_NO_DOAS=1 is the test hook that says so).

What the tests cover is what went wrong on real hardware: "Install now" that
did nothing and could be clicked again, a window that could be closed over a
running installation, no way back after a failure, and a network page that
did not notice the connection.
"""
import importlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.path.dirname(HERE)

try:
    importlib.import_module("PyQt6.QtQml")
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


def find_tree():
    for d in (os.environ.get("LUNABSD_TREE"), os.path.dirname(INSTALLER),
              os.path.join(os.path.dirname(INSTALLER), "lunabsd-setup")):
        if d and os.path.isfile(os.path.join(d, "lib", "wizard.sh")):
            return d
    sys.exit("behaviour-test: no LunaBSD tree (set LUNABSD_TREE, or clone lunabsd-setup next to this repository)")


# ------------------------------------------------------------ the stand-in ---

FAKE_INSTALL_SH = r"""#!/bin/sh
# Stand-in install.sh for tests/behaviour-test.py: the run protocol of the real
# one (state directory, --status, --probe, --stop, --cleanup, --run-id) and
# nothing else.
#   FBS_STATE_DIR  the state directory
#   FAKE_DIR       probe.txt (what --probe prints), stale.txt (printed until
#                  --cleanup ran), cleanup.txt (what --cleanup prints); it
#                  leaves for the test: starts (one line per start), probes,
#                  cleanups, config-perms, install.log
#   FAKE_MODE      slow (runs until stopped) | ok (a few steps, then done) |
#                  fail (exit 1, silent) | error (an ERROR line, exit 1) |
#                  crash (killed hard, as by a power cut) |
#                  stubborn (the first TERM does not stop it)
set -u
SD=${FBS_STATE_DIR:?}
FD=${FAKE_DIR:?}
MODE=${FAKE_MODE:-slow}
LOGF=${LUNA_INSTALL_LOG:-$FD/install.log}

field() { sed -n "s/^$1=//p" "$SD/status" 2> /dev/null | head -1; }
# live: an installation holds the lock (status running or stopping, its pid exists)
live() {
	case "$(field state)" in
	running|stopping) kill -0 "$(field pid)" 2> /dev/null ;;
	*) return 1 ;;
	esac
}
put() {	# STATE [EXIT CLEANUP LEFT]
	{
		echo "run=$RUN"; echo "pid=$$"; echo "state=$1"
		[ -n "$IMODE" ] && echo "mode=$IMODE"
		echo "disk=${IDISK:-nda0}"
		[ -n "${2:-}" ] && echo "exit=$2"
		[ -n "${3:-}" ] && echo "cleanup=$3"
		[ -n "${4:-}" ] && echo "left=$4"
		[ -n "${CLEANING:-}" ] && echo "cleaning=$CLEANING"
		:
	} > "$SD/status.tmp"
	mv "$SD/status.tmp" "$SD/status"
}
say() { echo "$*"; echo "$*" >> "$LOGF"; }

case "${1:-}" in
--probe)
	echo probe >> "$FD/probes"
	# (a probe that dies half-way: one disk line, then an error)
	if [ -f "$FD/probefail" ]; then printf 'disk\tnda0\t1000204886016\tdisk\tno\tempty\t\t1000204886016\tno\tthe disk is empty\tno\n'; echo "install.sh: gpart: something broke" >&2; exit 1; fi
	if live || [ -f "$FD/lockheld" ]; then printf 'busy\t%s\t%s\n' "$(field pid)" "$(field run)"; exit 0; fi
	cat "$FD/probe.txt"
	[ -f "$FD/cleaned" ] || cat "$FD/stale.txt" 2> /dev/null
	exit 0 ;;
--status)
	[ -f "$SD/status" ] || { echo idle; exit 0; }
	# (a --cleanup holds the lock and leaves the status of the run before it)
	[ -f "$FD/lockheld" ] && { printf 'busy\t%s\t%s\n' "$(field pid)" "$(field run)"; exit 0; }
	case "$(field state)" in
	running|stopping)
		if live; then printf 'busy\t%s\t%s\n' "$(field pid)" "$(field run)"
		else printf 'crashed\t%s\n' "$(field run)"; fi ;;
	*) printf 'ended\t%s\t%s\t%s\n' "$(field run)" "$(field state)" "$(field exit)" ;;
	esac
	exit 0 ;;
--stop)
	live || { echo "not running"; exit 0; }
	: > "$SD/stop"
	pid=$(field pid)
	kill -TERM "$pid" 2> /dev/null
	i=0
	while kill -0 "$pid" 2> /dev/null && [ $i -lt "${FAKE_STOP_TICKS:-100}" ]; do sleep 0.1; i=$((i + 1)); done
	if kill -0 "$pid" 2> /dev/null; then echo "still running"; exit 1; fi
	echo stopped
	exit 0 ;;
--cleanup)
	echo "$2" >> "$FD/cleanups"
	: > "$FD/cleaned"
	cat "$FD/cleanup.txt" 2> /dev/null
	exit 0 ;;
esac

# a start: --config FILE --yes --consume-config --run-id NONCE
CONF="" RUN=""
while [ $# -gt 0 ]; do
	case "$1" in
	--config) CONF=$2; shift ;;
	--run-id) RUN=$2; shift ;;
	esac
	shift
done
echo "${RUN:-none}" >> "$FD/starts"
echo "$0 $*" >> "$FD/argv"
mkdir -p "$SD"
if live; then
	echo "Another installation is running (pid $(field pid))." > "$SD/refused.$RUN"
	exit 75
fi
rm -rf "$SD"/* 2> /dev/null
IMODE="" IDISK=""
put running
exec >> "$SD/out" 2>&1
ls -l "$CONF" | cut -c1-10 > "$FD/config-perms"
. "$CONF"
rm -f "$CONF"
IMODE=$INSTALL_MODE IDISK=$INSTALL_DISK
put running
: > "$LOGF"
trap 'put stopping; say "Stopping the installation"
	sleep 0.8   # (removing the partitions takes a while)
	if [ "$IMODE" = alongside ]; then say "  removed the unfinished partition nda0p5"; put stopped 143 complete
	else put stopped 143 erased; fi
	exit 143' TERM
case "$MODE" in
ok)
	for t in "Partitioning nda0" "Creating the ZFS pool zroot" "Finishing"; do say "==== $t ===="; sleep 0.1; done
	printf 'LunaBSD is installed.\n\nRemove the USB stick and restart the computer.\n\nStart it from the firmware boot menu.\n' > "$SD/result"
	put done 0
	exit 0 ;;
fail)
	echo "install.sh: could not start (a stand-in for a failure with no output)" >> "$LOGF"
	put failed 1 none
	exit 1 ;;
error)
	say "ERROR: the fake disk is on fire"
	# (install.sh's cleanup: the status says stopping, cleaning=failure, a while)
	CLEANING=failure put stopping
	sleep 1.5
	put failed 1 complete
	exit 1 ;;
crash)
	say "==== Partitioning nda0 ===="
	sleep 0.3
	kill -KILL $$ ;;
stubborn)
	# the first TERM comes in the middle of a long step: it says stopping, and
	# goes on (as install.sh does until the step's program ends); the second stops it
	trap 'put stopping; say "Stopping when this step ends"
		if [ -f "$FD/termed" ]; then say "  removed the unfinished partition nda0p5"; put stopped 143 complete; exit 143; fi
		: > "$FD/termed"' TERM
	say "==== Partitioning nda0 ===="
	n=0
	while [ $n -lt 1200 ]; do n=$((n + 1)); sleep 0.1; done
	put failed 1 complete
	exit 1 ;;
*)
	say "==== Partitioning nda0 ===="
	n=0
	while [ $n -lt 1200 ]; do
		n=$((n + 1)); say "       [$n/999] Fetching pkg-$n.pkg"; sleep 0.1
	done
	put failed 1 complete
	exit 1 ;;
esac
"""

# ---------------------------------------------------------------- harness ---
# (only used in the program of one test: --child NAME)


class Harness:
    """The installer window and what a test needs to look at it."""

    def __init__(self, demo=False):
        from PyQt6.QtCore import QUrl, qInstallMessageHandler
        from PyQt6.QtGui import QGuiApplication
        from PyQt6.QtQml import QQmlApplicationEngine
        from PyQt6.QtQuick import QQuickWindow
        from luna_installer import app, backend
        from luna_installer import demo as demo_data
        self.app_mod, self.backend, self.demo = app, backend, demo_data
        self.problems = []
        self.qml_messages = []

        def handler(_mode, _context, message):
            print(message, file=sys.stderr)
            if "qml" in message.lower() or "file://" in message:
                self.qml_messages.append(message)
        qInstallMessageHandler(handler)
        os.environ["QT_QUICK_CONTROLS_STYLE"] = "Basic"
        app.POLL_MS = 100            # (the state directory is read often: faster tests)
        self.qt = QGuiApplication(sys.argv[:1])
        # the internet is not looked at from a test (it would reach the real one)
        if not demo:
            app.Installer._measure = lambda me: me._netResult.emit(0)
        self.installer = app.Installer("install", demo)
        self.notices = []
        self.installer.notice.connect(self.notices.append)
        self.engine = QQmlApplicationEngine()
        self.engine.rootContext().setContextProperty("installer", self.installer)
        self.engine.load(QUrl.fromLocalFile(os.path.join(backend.INSTALLER, "qml", "Main.qml")))
        if not self.engine.rootObjects():
            raise SystemExit("Main.qml did not load")
        self.root = self.engine.rootObjects()[0]
        assert isinstance(self.root, QQuickWindow)

    # -- looking
    def expect(self, ok, text):
        if not ok:
            self.problems.append(text)
            print("FAIL: " + text, file=sys.stderr)
        return ok

    def spin(self, until, seconds=10.0):
        """Run Qt's event loop until until() is true, or the time is up."""
        from PyQt6.QtCore import QCoreApplication
        end = time.time() + seconds
        while not until() and time.time() < end:
            QCoreApplication.processEvents()
            time.sleep(0.005)
        return bool(until())

    def wait(self, seconds):
        self.spin(lambda: False, seconds)

    def settle(self):
        """Wait for what the window starts with (the probe, the first check)."""
        inst = self.installer
        self.spin(lambda: not inst.probing and not inst.checkingNetwork, 10)

    def page(self):
        return self.root.property("currentPage")

    def items(self, item=None):
        """Every visible item of the window, depth first."""
        item = item if item is not None else self.root.contentItem()
        if item is None or not item.isVisible():
            return
        yield item
        for child in item.childItems():
            yield from self.items(child)

    def find(self, text, kind=None):
        """A visible item whose text is `text` (kind: the start of its type's name: LButton, MenuRow)."""
        for item in self.items():
            if text in (item.property("text"), item.property("title"), item.property("label")):
                if kind is None or item.metaObject().className().startswith(kind):
                    return item
        return None

    def texts(self):
        out = []
        for item in self.items():
            for name in ("text", "title"):
                t = item.property(name)
                if isinstance(t, str):
                    out.append(t)
        return out

    def no_undefined(self, where):
        bad = [t for t in self.texts() if "undefined" in t]
        self.expect(not bad, "%s shows 'undefined': %r" % (where, bad[:1]))

    # -- doing
    def click(self, item):
        """A click with the mouse, on the middle of the item."""
        from PyQt6.QtCore import QCoreApplication, QEvent, QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        assert item is not None, "nothing to click"
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        for kind, buttons in ((QEvent.Type.MouseButtonPress, left), (QEvent.Type.MouseButtonRelease, none)):
            QCoreApplication.sendEvent(self.root, QMouseEvent(kind, point, point, left, buttons, Qt.KeyboardModifier.NoModifier))
            self.wait(0.05)

    def click_text(self, text, kind="LButton"):
        item = self.find(text, kind)
        if not self.expect(item is not None, "there is no '%s' to click" % text):
            return False
        if not self.expect(item.isEnabled(), "'%s' is disabled" % text):
            return False
        self.click(item)
        return True

    def call(self, method, *args):
        from PyQt6.QtCore import QMetaObject, Qt, Q_ARG
        QMetaObject.invokeMethod(self.root, method, Qt.ConnectionType.DirectConnection,
                                 *[Q_ARG("QVariant", a) for a in args])

    def prop(self, name):
        return self.root.property(name)

    @staticmethod
    def value(v):
        """A JavaScript value from a property, as Python."""
        return v.toVariant() if hasattr(v, "toVariant") else v

    def ready_to_install(self):
        """Startup done (the probe answered), the answers filled in, on the Summary page."""
        inst = self.installer
        if not self.expect(self.spin(lambda: not inst.probing and inst.probe.get("disks"), 10),
                           "the probe did not answer"):
            return False
        self.call("demoFill", "")
        self.call("gotoPage", self.prop("summaryPage"))
        self.wait(0.8)
        return True

    def finish(self):
        """The end of a test: nothing left running, no QML warning, no caught error."""
        from PyQt6.QtCore import QCoreApplication
        inst = self.installer
        if inst.installing:
            inst.stopInstall()
            self.spin(lambda: not inst.installing, 20)
        self.expect(not self.qml_messages, "QML problems: %s" % "; ".join(self.qml_messages[:3]))
        self.expect(not self.app_mod.FAULTS, "errors caught in: %s" % ", ".join(self.app_mod.FAULTS))
        inst.close()
        self.engine.deleteLater()
        QCoreApplication.processEvents()
        return not self.problems


def fake_dir():
    return os.environ["FAKE_DIR"]


def fake_lines(name):
    try:
        with open(os.path.join(fake_dir(), name), encoding="utf-8") as f:
            return f.read().splitlines()
    except OSError:
        return []


def leftover_answers():
    """Temporary folders of answers files that are still there."""
    return [d for d in os.listdir(os.environ["TMPDIR"]) if d.startswith("luna-installer-")]


def start_run_outside(backend, mode="slow", run="earlier"):
    """An installation that was started before this window opened (by an earlier
    window, say): the stand-in, started in the background as the installer does."""
    conf = os.path.join(os.environ["TMPDIR"], "earlier.conf")
    with open(conf, "w") as f:
        f.write("INSTALL_MODE=alongside\nINSTALL_DISK=nda0\n")
    cmd = backend.launch_command(os.path.join(backend.REPO, "install.sh"), conf, run, prefix=(), daemon=False)
    subprocess.run(cmd, env=dict(os.environ, FAKE_MODE=mode), check=True)
    end = time.time() + 5
    while time.time() < end and backend.read_status(os.environ["FBS_STATE_DIR"]).get("run") != run:
        time.sleep(0.02)


# ------------------------------------------------------------- the tests ---

def t_summary_and_install(h):
    """The Summary page lists the plan; Install now opens the Install page at
    once; a second click starts nothing; the answers file is not left behind."""
    inst = h.installer
    if not h.ready_to_install():
        return
    page = h.page()
    rows = h.value(page.property("rows"))
    h.expect(len(rows) >= 8, "the Summary page has %d rows in its plan" % len(rows))
    h.expect(any(r[0] == "Disk" for r in rows), "the Summary plan has no 'Disk' row")
    h.expect(page.property("ready") is True, "Install now is not enabled (hint: %r)" % page.property("hint"))
    button = h.find("Install now", "LButton")
    if not h.expect(button is not None and button.isEnabled(), "no enabled 'Install now' button"):
        return
    start = time.time()
    h.click(button)
    h.click(button)          # (a second click, at once)
    h.expect(h.spin(lambda: h.prop("page") == h.prop("installPage"), 1.0),
             "the Install page did not open within a second of the click (page %s, state %s)" % (h.prop("page"), inst.installState))
    h.expect(time.time() - start < 1.5, "opening the Install page took too long")
    # whatever else asks to start again (a key, a second window of the page...) starts nothing
    h.call("beginInstall")
    h.call("gotoPage", h.prop("summaryPage"))
    h.call("next")
    h.call("gotoPage", h.prop("installPage"))
    h.expect(inst.installState == "running", "installState is %r after the click" % inst.installState)
    h.expect(h.spin(lambda: "==== Partitioning nda0 ====" in inst.logText, 5), "the installation's output does not reach the log view")
    h.wait(1.0)
    h.expect(len(fake_lines("starts")) == 1, "install.sh was started %d times (the second click must do nothing): %s"
             % (len(fake_lines("starts")), fake_lines("starts")))
    h.expect(fake_lines("config-perms") == ["-rw-------"], "the answers file was not private: %s" % fake_lines("config-perms"))
    h.expect(h.spin(lambda: not leftover_answers(), 3), "the folder of the answers file is still there: %s" % leftover_answers())
    # the password is in the answers file only: not in a command line, the state, the log, or what the window shows
    secret = "correct horse battery"
    found = []
    for base in (os.environ["FBS_STATE_DIR"], fake_dir()):
        for name in os.listdir(base):
            path = os.path.join(base, name)
            if os.path.isfile(path) and name != "probe.txt":
                with open(path, encoding="utf-8", errors="replace") as f:
                    if secret in f.read():
                        found.append(path)
    h.expect(not found, "the password is in: %s" % found)
    h.expect(secret not in inst.logText + " ".join(h.texts()), "the password is shown")
    h.no_undefined("the Install page")
    notes = " ".join(h.texts())
    h.expect("closed or lost" in notes and "goes on" in notes, "the Install page does not say that the installation goes on without the window")


def t_close_and_stop(h):
    """Closing the window during an installation keeps it and opens 'Stop the
    installation?'; Keep installing leaves it running; Stop removes what it
    made and ends on the last page, saying that nothing is lost."""
    inst = h.installer
    if not h.ready_to_install():
        return
    states = []
    inst.installStateChanged.connect(lambda: states.append(inst.installState))
    h.click_text("Install now")
    h.expect(h.spin(lambda: h.prop("page") == h.prop("installPage"), 2), "the Install page did not open")
    h.expect(h.spin(lambda: h.backend.read_status(os.environ["FBS_STATE_DIR"]).get("state") == "running", 5), "install.sh did not start")
    closed = h.root.close()
    h.wait(0.5)
    h.expect(h.root.isVisible(), "the window closed during the installation (close() said %r)" % closed)
    h.expect(h.prop("stopDialogOpen") is True, "closing the window did not open 'Stop the installation?'")
    h.expect("partitions it made are removed" in " ".join(h.texts()), "the question does not say what Stop does")
    h.root.close()           # (again: still one question)
    h.wait(0.2)
    # Escape in the question is "Keep installing"
    from PyQt6.QtCore import QCoreApplication, QEvent, Qt
    from PyQt6.QtGui import QKeyEvent
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QCoreApplication.sendEvent(h.root, QKeyEvent(kind, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    h.wait(0.5)
    h.expect(h.prop("stopDialogOpen") is False, "Escape did not close the question")
    h.expect(inst.installState == "running", "keeping the installation changed its state to %r" % inst.installState)
    # the other ways out are refused too
    inst.reboot()
    inst.poweroff()
    h.wait(0.3)
    h.expect(h.prop("stopDialogOpen") is True, "Restart or Power off during the installation did not ask first")
    h.expect(inst.shutdownAsked == "", "the computer was asked to shut down during the installation")
    h.click_text("Keep installing")
    h.wait(0.3)
    h.expect(h.prop("stopDialogOpen") is False and inst.installState == "running", "Keep installing did not keep it running")
    # Stop
    h.root.close()
    h.wait(0.3)
    h.click_text("Stop")
    h.expect(h.spin(lambda: inst.installState == "stopping", 1), "Stop did not say 'stopping' (state %s)" % inst.installState)
    h.expect(h.prop("page") == h.prop("installPage") and "Stopping" in " ".join(h.texts()), "the page does not say that it is stopping")
    h.expect(h.spin(lambda: inst.installState == "failed", 20), "the installation did not end after Stop (state %s)" % inst.installState)
    h.expect(states == ["running", "stopping", "failed"], "the states were %s" % states)
    h.expect(h.spin(lambda: h.prop("page") == h.prop("donePage"), 2), "the last page did not open after Stop")
    h.wait(0.5)
    h.expect(inst.resultCleanup == "Nothing is lost: the partitions the installer had made were removed.",
             "what the last page says about the disk: %r" % inst.resultCleanup)
    h.expect(inst.resultDetails == "You stopped the installation.", "the cause: %r" % inst.resultDetails)
    h.expect("Stopping the installation" in inst.resultLogTail, "the end of the log is missing: %r" % inst.resultLogTail[-80:])
    shown = " ".join(h.texts())
    h.expect("Nothing is lost" in shown, "the last page does not show 'Nothing is lost'")
    h.no_undefined("the last page")
    h.expect(h.find("Back to the disk", "LButton") is not None, "the last page has no 'Back to the disk'")
    # now the window may close
    h.root.close()
    h.wait(0.2)
    h.expect(h.prop("stopDialogOpen") is False, "the question opened although nothing runs")


def t_question_ends_with_the_run(h):
    """'Stop the installation?' is open when the installation ends on its own
    (here: killed from outside): the question goes, the last page shows."""
    inst = h.installer
    if not h.ready_to_install():
        return
    h.click_text("Install now")
    h.expect(h.spin(lambda: h.backend.read_status(os.environ["FBS_STATE_DIR"]).get("state") == "running", 5), "install.sh did not start")
    h.root.close()
    h.wait(0.5)
    h.expect(h.prop("stopDialogOpen") is True, "closing the window did not open 'Stop the installation?'")
    pid = h.backend.status_pid(h.backend.read_status(os.environ["FBS_STATE_DIR"]))
    h.expect(pid > 1, "no pid in the status")
    if pid > 1:
        os.kill(pid, signal.SIGKILL)
    h.expect(h.spin(lambda: inst.installState == "failed", 15), "the killed installation did not end the page (state %s)" % inst.installState)
    h.wait(0.5)
    h.expect(h.prop("stopDialogOpen") is False, "'Stop the installation?' stayed open after the installation ended")
    h.expect(h.prop("page") == h.prop("donePage"), "the last page did not open (page %s)" % h.prop("page"))


def t_failure_page(h):
    """A run that fails without a word: the last page has the end of the log, what
    happened to the disk and no 'undefined'; Back to the disk looks again and
    returns to the Disk page."""
    inst = h.installer
    if not h.ready_to_install():
        return
    probes = len(fake_lines("probes"))
    h.root.setProperty("eraseConfirmed", True)
    h.click_text("Install now")
    h.expect(h.spin(lambda: inst.installState == "failed", 10), "the failing installation did not reach 'failed' (state %s)" % inst.installState)
    h.expect(h.spin(lambda: h.prop("page") == h.prop("donePage"), 2), "the last page did not open")
    h.wait(0.7)
    h.expect("exit code 1" in inst.resultDetails and "without saying why" in inst.resultDetails, "the cause: %r" % inst.resultDetails)
    h.expect(inst.resultCleanup == "Nothing was changed on the disk.", "what the last page says about the disk: %r" % inst.resultCleanup)
    h.expect("could not start" in inst.resultLogTail, "the end of the log (the log file) is missing: %r" % inst.resultLogTail)
    shown = " ".join(h.texts())
    h.expect("could not start" in shown, "the log is not on the page")
    h.no_undefined("the last page")
    for name in ("Copy log", "Save log", "Open terminal", "Power off", "Back to the disk"):
        h.expect(h.find(name, "LButton") is not None, "the last page has no '%s'" % name)
    # the log can be saved in the home folder
    inst.saveLog()
    h.wait(0.4)
    h.expect(any("was saved as" in n for n in h.notices), "Save log said nothing: %s" % h.notices)
    h.click_text("Understood")
    h.wait(0.4)
    saved = [f for f in os.listdir(os.environ["HOME"]) if f.startswith("luna-install-log-")]
    h.expect(len(saved) == 1, "Save log made %d files in the home folder" % len(saved))
    if saved:
        with open(os.path.join(os.environ["HOME"], saved[0]), encoding="utf-8") as f:
            h.expect("could not start" in f.read(), "the saved log has not got the log in it")
    # back to the disk: a new look, the Disk page, nothing left over
    h.click_text("Back to the disk")
    h.expect(h.spin(lambda: h.prop("page") == h.prop("diskPage"), 2), "'Back to the disk' did not open the Disk page")
    h.expect(inst.installState == "idle", "after 'Back to the disk' the state is %r" % inst.installState)
    h.expect(h.prop("eraseConfirmed") is False, "the tick under 'erase' survived a failure")
    h.expect(h.spin(lambda: len(fake_lines("probes")) > probes, 5), "the disks were not looked at again")


def t_error_line(h):
    """An ERROR line of install.sh is the cause on the last page."""
    inst = h.installer
    if not h.ready_to_install():
        return
    h.click_text("Install now")
    # while install.sh cleans up after its error: not "Stopping" (nobody asked for that)
    h.expect(h.spin(lambda: inst.installState == "stopping", 5), "the cleanup was not shown (state %s)" % inst.installState)
    h.wait(0.3)
    h.expect(h.page().property("title") == "Cleaning up" and inst.runCleaning == "failure",
             "the page during the cleanup after an error: %r" % h.page().property("title"))
    h.expect(any("A problem ended the installation" in t for t in h.texts()), "the page does not say a problem ended it")
    h.expect(h.spin(lambda: inst.installState == "failed", 10), "no end (state %s)" % inst.installState)
    h.expect(inst.resultDetails == "The installation stopped with an error: the fake disk is on fire", repr(inst.resultDetails))
    h.expect(inst.resultCleanup.startswith("Nothing is lost"), repr(inst.resultCleanup))


def t_success(h):
    """A run that finishes: the Install page, then the last page with the result."""
    inst = h.installer
    if not h.ready_to_install():
        return
    h.click_text("Install now")
    h.expect(h.spin(lambda: inst.installState == "done", 15), "the installation did not finish (state %s)" % inst.installState)
    h.expect(h.spin(lambda: h.prop("page") == h.prop("donePage"), 2), "the last page did not open")
    h.wait(0.5)
    h.expect("firmware boot menu" in inst.resultDetails, repr(inst.resultDetails))
    h.expect(h.find("Restart now", "LButton") is not None, "no 'Restart now'")
    h.no_undefined("the last page")
    inst.reboot()                    # (finished: allowed; the test hook records it)
    h.expect(inst.shutdownAsked == "-r", "Restart now after the installation did nothing")


def t_crash(h):
    """install.sh killed hard (no final status): the window says so."""
    inst = h.installer
    if not h.ready_to_install():
        return
    h.click_text("Install now")
    h.expect(h.spin(lambda: inst.installState == "failed", 15), "a killed installation did not end the page (state %s)" % inst.installState)
    h.expect("no longer running" in inst.resultDetails, repr(inst.resultDetails))
    h.expect("Back to the disk" in inst.resultCleanup, repr(inst.resultCleanup))


def t_reattach_busy(h):
    """The window opens while an installation runs (an earlier window was closed
    or lost): it goes straight to the Install page and follows it."""
    inst = h.installer
    h.expect(h.spin(lambda: inst.installState == "running", 5), "the running installation was not found (state %s)" % inst.installState)
    h.expect(h.spin(lambda: h.prop("page") == h.prop("installPage"), 2), "the Install page did not open (page %s)" % h.prop("page"))
    h.expect(h.spin(lambda: "==== Partitioning nda0 ====" in inst.logText, 5), "what it printed before is not shown")
    h.expect(inst.fraction > 0, "no progress is shown")
    h.expect(len(fake_lines("starts")) == 1 and fake_lines("probes") == [], "the window started or probed again over the running installation")
    h.expect(h.find("Stop installation", "LButton") is not None, "no 'Stop installation'")
    h.no_undefined("the Install page")
    h.root.close()
    h.wait(0.4)
    h.expect(h.prop("stopDialogOpen") is True, "closing the re-attached window did not ask first")
    h.click_text("Stop")
    h.expect(h.spin(lambda: inst.installState == "failed", 20), "Stop on the re-attached run did not end it (state %s)" % inst.installState)
    h.expect(inst.resultCleanup.startswith("Nothing is lost"), repr(inst.resultCleanup))


def t_reattach_crashed(h):
    """The last installation stopped without a trace of an end (power lost): the
    window offers to remove what it left, and looks at the disks again."""
    inst = h.installer
    h.expect(h.spin(lambda: h.prop("leftoverDialogOpen") is True, 5), "no offer to remove what the stopped installation left")
    h.expect(inst.installState == "idle", "state %s" % inst.installState)
    h.expect(h.spin(lambda: not inst.probing and inst.probe.get("disks"), 5), "the disks were not looked at")
    h.expect(any("nda0" in t for t in h.texts()), "the offer does not name the disk")
    probes = len(fake_lines("probes"))
    h.click_text("Remove what the stopped installation left")
    h.expect(h.spin(lambda: fake_lines("cleanups") == ["nda0"], 5), "install.sh --cleanup nda0 did not run: %s" % fake_lines("cleanups"))
    h.expect(h.spin(lambda: h.prop("leftoverDialogOpen") is False, 5), "the offer stayed after the removal")
    h.expect(h.spin(lambda: [r["kind"] for r in inst.cleanupReport] == ["removed", "removed"], 5),
             "the removal is not reported: %r" % (inst.cleanupReport,))
    h.expect(h.spin(lambda: len(fake_lines("probes")) > probes and not inst.probing, 5), "the disks were not looked at after the removal")
    h.expect(inst.staleDisks == [], "the removed partitions are still listed: %r" % (inst.staleDisks,))


def t_lock_without_a_run(h):
    """A lock is held (a --cleanup) and the status is the one of a run that ended:
    the window is not taken to that old run's pages; it carries on with the probe."""
    inst = h.installer
    h.expect(h.spin(lambda: len(fake_lines("probes")) >= 2, 8), "the window did not look at the computer again")
    h.expect(inst.installState == "idle" and h.prop("page") == 0 and h.prop("leftoverDialogOpen") is False,
             "state %s, page %s" % (inst.installState, h.prop("page")))
    os.remove(os.path.join(fake_dir(), "lockheld"))       # (the cleanup is over)
    h.expect(h.spin(lambda: not inst.probing and inst.probe.get("disks"), 10), "the disks did not come after the lock was released")
    h.expect(inst.installState == "idle" and h.prop("page") == 0, "state %s, page %s" % (inst.installState, h.prop("page")))


def t_reattach_ended(h):
    """The installation finished while no window was open (the window was
    closed or lost): the window opens on its last page, with the result and the
    Secure Boot code, and notes that it showed it."""
    inst = h.installer
    h.expect(h.spin(lambda: inst.installState == "done", 5), "a finished run was not shown: state %s" % inst.installState)
    h.expect(h.spin(lambda: h.prop("page") == h.prop("donePage"), 2), "the last page did not open")
    h.wait(0.5)
    h.expect("firmware boot menu" in inst.resultDetails, repr(inst.resultDetails))
    h.expect(inst.resultMok == "40718263", "the Secure Boot code is missing: %r" % inst.resultMok)
    h.expect(h.find("Restart now", "LButton") is not None, "no 'Restart now'")
    h.no_undefined("the last page")
    with open(h.app_mod.SHOWN_FILE, encoding="utf-8") as f:
        h.expect(f.read().strip() == "old", "the run was not noted as shown")


def t_reattach_ended_shown(h):
    """The last run ended and a window showed it already: nothing special at the start."""
    inst = h.installer
    h.expect(h.spin(lambda: not inst.probing and inst.probe.get("disks"), 5), "the probe did not run")
    h.wait(0.5)
    h.expect(inst.installState == "idle" and h.prop("leftoverDialogOpen") is False and h.prop("page") == 0,
             "an ended run changed the start: state %s, page %s" % (inst.installState, h.prop("page")))


def t_stop_gives_up(h):
    """install.sh --stop gives up (the run is in the middle of a long step): the
    window says so and offers Stop again, although the run's status says
    stopping; the second Stop ends it."""
    inst = h.installer
    if not h.ready_to_install():
        return
    os.environ["FAKE_STOP_TICKS"] = "10"        # (--stop waits 1 s, not 10)
    h.click_text("Install now")
    h.expect(h.spin(lambda: h.backend.read_status(os.environ["FBS_STATE_DIR"]).get("state") == "running", 5), "install.sh did not start")
    h.wait(0.6)
    inst.stopInstall()
    h.expect(inst.installState == "stopping", "state %s" % inst.installState)
    h.expect(h.spin(lambda: inst.installState == "running", 6), "a stop that gave up still says stopping")
    h.expect(h.backend.read_status(os.environ["FBS_STATE_DIR"]).get("state") == "stopping", "(the stand-in did not say stopping)")
    h.wait(1.5)                                     # (several polls of a status that says stopping)
    h.expect(inst.installState == "running", "the page went back to stopping: %s" % inst.installState)
    button = h.find("Stop installation", "LButton")
    h.expect(button is not None and button.property("enabled"), "Stop cannot be pressed again")
    inst.stopInstall()
    h.expect(h.spin(lambda: inst.installState == "failed", 10), "the second Stop did not end it (state %s)" % inst.installState)
    h.expect(inst.resultCleanup.startswith("Nothing is lost"), repr(inst.resultCleanup))


def t_cleanup_nothing_left(h):
    """--cleanup finds nothing to remove (it says nothing, exit 0): the report says
    so, not that the cleanup failed."""
    inst = h.installer
    h.expect(h.spin(lambda: not inst.probing and inst.probe.get("disks"), 10), "the probe did not run")
    inst.cleanupDisk("nda0")
    h.expect(h.spin(lambda: not inst.cleanupBusy, 5), "the removal did not end")
    h.expect([(r["kind"], r["text"]) for r in inst.cleanupReport] == [("removed", "Nothing was left to remove.")],
             "the report: %r" % (inst.cleanupReport,))


def t_probe_fails_on_disk_page(h):
    """A look at the disks that fails (after "Back to the disk"): the Disk page
    offers no disk from it, says so, and Try again looks again."""
    inst = h.installer
    h.expect(h.spin(lambda: not inst.probing and inst.probe.get("disks"), 10), "the probe did not run")
    h.call("gotoPage", h.prop("diskPage"))
    open(os.path.join(fake_dir(), "probefail"), "w").close()
    inst.startProbe()
    h.expect(h.spin(lambda: not inst.probing and inst.probeError != "", 10), "the failed probe is not reported")
    h.wait(0.5)
    h.expect(inst.probe.get("disks") == [], "disks from a failed probe are offered: %r" % (inst.probe.get("disks"),))
    h.expect(any("Could not check the disks" in t.upper().title() or "COULD NOT CHECK THE DISKS" in t.upper() for t in h.texts()),
             "the Disk page does not say that the check failed")
    h.expect(h.page().property("ready") is False, "Next is possible after a failed check")
    os.remove(os.path.join(fake_dir(), "probefail"))
    h.click_text("Try again")
    h.expect(h.spin(lambda: not inst.probing and inst.probeError == "" and inst.probe.get("disks"), 10),
             "Try again did not look again")


def t_stale_on_disk_page(h):
    """Stale partitions of the probe are listed on the Disk page, with a button
    that removes them and looks again."""
    inst = h.installer
    h.expect(h.spin(lambda: not inst.probing and inst.probe.get("disks"), 10), "the probe did not run")
    h.expect(len(inst.staleDisks) == 1, "stale disks: %r" % (inst.staleDisks,))
    h.call("gotoPage", h.prop("diskPage"))
    h.wait(0.8)
    h.expect(h.find("Remove the unfinished installation (106 GB)", "LButton") is not None,
             "no button to remove the unfinished installation: %s" % [t for t in h.texts() if "nfinished" in t])
    h.expect(any("cannot check" in t and "left alone" in t for t in h.texts()), "the partition that cannot be checked is not mentioned")
    h.click_text("Remove the unfinished installation (106 GB)")
    h.expect(h.spin(lambda: fake_lines("cleanups") == ["nda0"], 5), "--cleanup nda0 did not run")
    h.expect(h.spin(lambda: inst.cleanupReport and not inst.cleanupBusy and not inst.probing, 8), "no report of the removal")
    h.wait(0.5)
    h.expect(any(t.startswith("Removed nda0p5") for t in h.texts()), "the removal is not shown: %s" % [t for t in h.texts() if "emoved" in t])
    h.expect(all("Remove the unfinished" not in (t or "") for t in h.texts()), "the removal button is still there")


def t_refused(h):
    """Another installation holds the lock when this one starts: its message is
    shown and this window follows the running one."""
    inst = h.installer
    if not h.ready_to_install():
        return
    start_run_outside(h.backend)
    h.click_text("Install now")
    h.expect(h.spin(lambda: any("Another installation is running" in n for n in h.notices), 5), "the refusal was not shown: %s" % h.notices)
    h.expect(h.spin(lambda: inst.installState == "running" and h.prop("page") == h.prop("installPage"), 5), "not following the running installation")
    h.expect(h.spin(lambda: "==== Partitioning nda0 ====" in inst.logText, 5), "the other installation's output is not shown")
    h.expect(h.spin(lambda: not leftover_answers(), 3), "the answers of the refused start were left behind: %s" % leftover_answers())
    h.expect(len(fake_lines("starts")) == 2, "starts: %s" % fake_lines("starts"))
    h.no_undefined("the Install page")


def t_log_follows(h):
    """The log view follows new lines only while its end is in view."""
    if not h.ready_to_install():
        return
    h.click_text("Install now")
    h.expect(h.spin(lambda: h.prop("page") == h.prop("installPage"), 2), "no Install page")
    page = h.page()
    flick = page.property("logFlick")
    if not h.expect(flick is not None, "the log view is not there"):
        return
    h.expect(h.spin(lambda: flick.property("contentHeight") > flick.property("height") + 200, 15), "the log did not fill the view")
    h.wait(0.5)
    end = lambda: flick.property("contentHeight") - flick.property("height")
    h.expect(flick.property("contentY") >= end() - 40 and page.property("logAtEnd") is True,
             "the log view does not follow the end (y %s of %s)" % (flick.property("contentY"), end()))
    # a person scrolls up to read: new lines must not pull the view down
    flick.setProperty("contentY", 0.0)
    before = flick.property("contentHeight")
    h.expect(h.spin(lambda: flick.property("contentHeight") > before + 60, 10), "no new lines came")
    h.expect(flick.property("contentY") < 40, "the view jumped from where it was (y %s)" % flick.property("contentY"))
    h.expect(page.property("logAtEnd") is False, "logAtEnd is true while scrolled up")
    # back to the end: it follows again
    flick.setProperty("contentY", float(end()))
    before = flick.property("contentHeight")
    h.expect(h.spin(lambda: flick.property("contentHeight") > before + 60, 10), "no new lines came")
    h.wait(0.5)
    h.expect(flick.property("contentY") >= end() - 40, "the view does not follow again after scrolling to the end (y %s of %s)"
             % (flick.property("contentY"), end()))
    # (the toggle: everything so far)
    h.expect(h.find("Show everything so far", "LButton") is not None, "no toggle for the whole log")
    h.expect(not any("No new output" in t for t in h.texts()), "'no new output' shown while lines come")


def t_network_delayed_address(h):
    """Wi-Fi connected, the address comes a few seconds later: the page finds out
    by itself (nobody goes back and forth)."""
    inst, demo = h.installer, h.demo
    h.app_mod.NET_WATCH_MS = 300
    demo.STATE.update(address_ms=2500)
    h.call("gotoPage", 2)
    h.expect(h.spin(lambda: not inst.wifiBusy and inst.wifiNetworks, 10), "the Wi-Fi list did not come")
    h.wait(1.0)
    h.expect(h.page().property("ready") is False, "Next is enabled before connecting")
    h.expect(h.find("Other network...", "LButton") is not None, "no 'Other network...' entry")
    h.expect(h.find("Network name") is None, "the field for a hidden network is there before it was asked for")
    h.click_text("Other network...")
    h.wait(0.3)
    h.expect(h.find("Network name") is not None, "'Other network...' shows no field for the name")
    inst.connectWifi("Home Network", "secret12")
    h.expect(h.spin(lambda: inst.wifiState.startswith("Connected to Home Network, waiting for an address"), 5),
             "no 'waiting for an address' (%r)" % inst.wifiState)
    h.expect(inst.online != 1, "online before the address")
    h.expect(h.spin(lambda: inst.online == 1, 10), "the page did not notice the connection by itself (online %s)" % inst.online)
    h.expect(h.spin(lambda: h.page().property("ready") is True, 2), "Next did not enable itself")
    h.expect(inst.wifiState == "Connected to Home Network", repr(inst.wifiState))


def t_network_watch_after_connect(h):
    """After Wi-Fi connected the program looks every few seconds by itself (the
    page is not even open: nothing else would look)."""
    inst, demo = h.installer, h.demo
    h.settle()
    h.app_mod.NET_WATCH_MS = 300
    demo.STATE.update(address_ms=2500)
    h.expect(h.prop("page") == 0, "the test starts on the Welcome page")
    inst.connectWifi("Home Network", "secret12")
    h.expect(h.spin(lambda: inst.wifiState.startswith("Connected to Home Network, waiting for an address"), 5),
             "no 'waiting for an address' (%r)" % inst.wifiState)
    h.expect(h.spin(lambda: inst.online == 1, 10), "the connection was not noticed by itself (online %s)" % inst.online)


def t_network_page_rechecks(h):
    """Not connected: the Network page looks again every few seconds (a cable
    plugged in later), and Next enables itself."""
    inst, demo = h.installer, h.demo
    h.settle()
    h.call("gotoPage", 2)
    h.wait(1.0)
    h.expect(inst.online == 0 and h.page().property("ready") is False, "the page starts online or ready")
    demo.STATE.update(online=True)         # (the cable is plugged in)
    h.expect(h.spin(lambda: inst.online == 1, 9), "the page did not look again by itself (online %s)" % inst.online)
    h.expect(h.spin(lambda: h.page().property("ready") is True, 2), "Next did not enable itself")


def t_wifi_scan_after_slow_probe(h):
    """The Wi-Fi card is only known when the slow probe has finished: the page
    that is already open starts the search by itself."""
    inst = h.installer
    h.call("gotoPage", 2)
    h.wait(0.8)
    h.expect(inst.probing and not inst.hasWifiCard, "the probe is not slow in this test")
    h.expect(inst.wifiNetworks == [] and not inst.wifiBusy, "a search started with no Wi-Fi card known")
    h.expect(h.spin(lambda: inst.hasWifiCard, 8), "the probe did not end")
    h.expect(h.spin(lambda: inst.wifiBusy or inst.wifiNetworks, 3), "the Wi-Fi search did not start by itself")
    h.expect(h.spin(lambda: len(inst.wifiNetworks) == 4, 5), "the Wi-Fi networks did not come: %r" % (inst.wifiNetworks,))


def t_network_gives_up(h):
    """Connected, but the address never comes: after the time is up the page says so."""
    inst, demo = h.installer, h.demo
    h.app_mod.NET_WATCH_MS, h.app_mod.NET_WATCH_S = 200, 2
    demo.STATE.update(address_ms=600000)
    inst.connectWifi("Home Network", "secret12")
    h.expect(h.spin(lambda: inst.wifiError.startswith("Connected to Home Network, but the internet cannot be reached"), 10),
             "no word after the time was up: %r %r" % (inst.wifiError, inst.wifiState))
    h.expect(inst.online == 0, "online %s" % inst.online)


def t_probe_race(h):
    """The check of the computer measured the internet before Wi-Fi was up; its
    answer comes after the check made since: it must not undo it."""
    inst, demo = h.installer, h.demo
    h.settle()
    demo.STATE.update(probe_ms=1500, online=True)
    inst.startProbe()
    inst.checkNetwork()
    h.expect(h.spin(lambda: inst.online == 1, 5), "the check did not find the internet")
    h.expect(h.spin(lambda: not inst.probing, 5), "the probe did not end")
    h.wait(0.3)
    h.expect(inst.probe.get("net") is False, "the probe's own answer is not 'no' (the test is not testing)")
    h.expect(inst.online == 1, "the slow probe's old answer put the network back to offline (online %s)" % inst.online)


def t_probe_newer_than_check_counts(h):
    """The probe measured after the last check: its answer is the newer one."""
    inst, demo = h.installer, h.demo
    h.settle()
    demo.STATE.update(online=True)
    inst.checkNetwork()
    h.expect(h.spin(lambda: inst.online == 1, 5), "the check did not find the internet")
    demo.STATE.update(probe_ms=300)
    inst.startProbe()
    h.expect(h.spin(lambda: not inst.probing, 5), "no probe")
    h.expect(inst.online == 0, "the probe's newer 'no' was not used (online %s)" % inst.online)


def t_recheck_is_queued(h):
    """A check asked for while another runs is not dropped: it runs afterwards,
    and the in-flight (older) answer does not stand."""
    inst, demo = h.installer, h.demo
    h.settle()
    demo.STATE.update(online=False)
    inst.checkNetwork()                 # measures "offline"
    h.wait(0.2)
    demo.STATE.update(online=True)      # (Wi-Fi came up meanwhile)
    inst.checkNetwork()                 # must not be dropped
    h.expect(h.spin(lambda: inst.online == 1, 6), "the second check was dropped: online %s" % inst.online)
    h.expect(not inst.checkingNetwork, "still checking")


TESTS = {
    # name: (function, stand-in FAKE_MODE, demo window?, what happens before the window opens)
    "summary_and_install": (t_summary_and_install, "slow", False, ""),
    "close_and_stop": (t_close_and_stop, "slow", False, ""),
    "question_ends_with_the_run": (t_question_ends_with_the_run, "slow", False, ""),
    "failure_page": (t_failure_page, "fail", False, ""),
    "error_line": (t_error_line, "error", False, ""),
    "success": (t_success, "ok", False, ""),
    "crash": (t_crash, "crash", False, ""),
    "refused": (t_refused, "slow", False, ""),
    "log_follows": (t_log_follows, "slow", False, ""),
    "reattach_busy": (t_reattach_busy, "slow", False, "busy"),
    "reattach_crashed": (t_reattach_crashed, "slow", False, "crashed"),
    "reattach_ended": (t_reattach_ended, "slow", False, "ended"),
    "reattach_ended_shown": (t_reattach_ended_shown, "slow", False, "ended-shown"),
    "stop_gives_up": (t_stop_gives_up, "stubborn", False, ""),
    "lock_without_a_run": (t_lock_without_a_run, "slow", False, "lockheld"),
    "stale_on_disk_page": (t_stale_on_disk_page, "slow", False, "stale"),
    "cleanup_nothing_left": (t_cleanup_nothing_left, "slow", False, ""),
    "probe_fails_on_disk_page": (t_probe_fails_on_disk_page, "slow", False, ""),
    "network_delayed_address": (t_network_delayed_address, "slow", True, ""),
    "network_watch_after_connect": (t_network_watch_after_connect, "slow", True, ""),
    "network_page_rechecks": (t_network_page_rechecks, "slow", True, ""),
    "network_gives_up": (t_network_gives_up, "slow", True, ""),
    "wifi_scan_after_slow_probe": (t_wifi_scan_after_slow_probe, "slow", True, "slowprobe"),
    "probe_race": (t_probe_race, "slow", True, ""),
    "probe_newer_than_check_counts": (t_probe_newer_than_check_counts, "slow", True, ""),
    "recheck_is_queued": (t_recheck_is_queued, "slow", True, ""),
}


def before_window(before):
    """What the state directory holds when the window opens."""
    sd = os.environ["FBS_STATE_DIR"]
    os.makedirs(sd, exist_ok=True)
    if before == "crashed":
        # a run whose process is gone, with no end written (the power was cut)
        dead = subprocess.Popen(["sh", "-c", "exit 0"])
        dead.wait()
        with open(os.path.join(sd, "status"), "w") as f:
            f.write("run=old\npid=%d\nstate=running\nmode=alongside\ndisk=nda0\n" % dead.pid)
        with open(os.path.join(fake_dir(), "cleanup.txt"), "w") as f:
            f.write("removed\tnda0p5\t106000000000\nremoved\tnda0p6\t8000000000\n")
    elif before in ("ended", "ended-shown"):
        from luna_installer import backend, demo as demo_data
        with open(os.path.join(sd, "status"), "w") as f:
            f.write("run=old\npid=1\nstate=done\nmode=alongside\ndisk=nda0\nexit=0\n")
        with open(os.path.join(sd, "out"), "w") as f:
            f.write("==== Partitioning nda0 ====\n==== Finishing ====\n")
        with open(os.path.join(sd, "result"), "w") as f:
            f.write(demo_data.RESULT % backend.read_distro())
        if before == "ended-shown":
            shown = os.path.join(os.environ["HOME"], ".cache", "luna-installer", "shown-run")
            os.makedirs(os.path.dirname(shown), exist_ok=True)
            with open(shown, "w") as f:
                f.write("old\n")
    elif before == "lockheld":
        with open(os.path.join(sd, "status"), "w") as f:
            f.write("run=old\npid=1\nstate=done\nmode=alongside\ndisk=nda0\nexit=0\n")
        with open(os.path.join(fake_dir(), "lockheld"), "w"):
            pass
    elif before == "stale":
        with open(os.path.join(fake_dir(), "stale.txt"), "w") as f:
            f.write("stale\tnda0\tnda0p5\t%d\tfbsd-zfs\tunfinished\n" % (98 * 1073741824))
            f.write("stale\tnda0\tnda0p6\t%d\tfbsd-swap\tempty\n" % (8 * 1073741824))
            f.write("stale\tnda0\tnda0p7\t1000\tfbsd-zfs1\tunknown\n")
        with open(os.path.join(fake_dir(), "cleanup.txt"), "w") as f:
            f.write("removed\tnda0p5\t%d\nremoved\tnda0p6\t%d\n" % (98 * 1073741824, 8 * 1073741824))


def child(name):
    """One test, in this program: the stand-in's state, the window, the test, the verdict."""
    sys.path.insert(0, INSTALLER)
    func, _mode, demo, before = TESTS[name]
    from luna_installer import backend
    from luna_installer import demo as demo_data
    with open(os.path.join(fake_dir(), "probe.txt"), "w", encoding="utf-8") as f:
        f.write(demo_data.PROBE)
    before_window(before)
    if before == "slowprobe":
        demo_data.STATE.update(probe_ms=3000)
    if before == "lockheld":
        backend.START_WAIT_S = 1.0
    if before == "busy":
        start_run_outside(backend)
    h = Harness(demo=demo)        # (Main.qml starts the probe and the check of the network)
    try:
        func(h)
    except Exception:
        import traceback
        traceback.print_exc()
        h.problems.append("the test itself failed with an error")
    ok = h.finish()
    print("PASS" if ok else "FAILED: %d problem(s)" % len(h.problems))
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0 if ok else 1)       # (no teardown of Qt: it can end in a crash that says nothing)


# --------------------------------------------------------------- the runner ---

@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class Behaviour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = tempfile.mkdtemp(prefix="luna-behaviour-tree-")
        real = find_tree()
        for rel in ("distro.conf", "lib/wizard.sh", "branding/lunabsd-logo.svg"):
            src = os.path.join(real, rel)
            if os.path.exists(src):
                os.makedirs(os.path.dirname(os.path.join(cls.tree, rel)), exist_ok=True)
                shutil.copy(src, os.path.join(cls.tree, rel))
        # Without lunabsd-branding next to it (lunabsd-setup alone, not a composed
        # tree) the logo is missing, and every page would warn that it cannot load it.
        logo = os.path.join(cls.tree, "branding", "lunabsd-logo.svg")
        if not os.path.exists(logo):
            os.makedirs(os.path.dirname(logo), exist_ok=True)
            with open(logo, "w") as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><circle cx="32" cy="32" r="24"/></svg>\n')
        with open(os.path.join(cls.tree, "install.sh"), "w") as f:
            f.write(FAKE_INSTALL_SH)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tree, ignore_errors=True)

    def run_test(self, name):
        work = tempfile.mkdtemp(prefix="luna-behaviour-")
        for sub in ("state", "fake", "tmp", "home", "bin"):
            os.makedirs(os.path.join(work, sub))
        for tool in ("setxkbmap", "kwriteconfig6", "dbus-send"):       # (never the keyboard of the machine this runs on)
            path = os.path.join(work, "bin", tool)
            with open(path, "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(path, 0o755)
        func, mode, demo, before = TESTS[name]
        env = dict(os.environ, LUNABSD_TREE=self.tree, FBS_STATE_DIR=os.path.join(work, "state"),
                   FAKE_DIR=os.path.join(work, "fake"), FAKE_MODE=mode, LUNA_NO_DOAS="1",
                   LUNA_INSTALL_LOG=os.path.join(work, "fake", "install.log"), TMPDIR=os.path.join(work, "tmp"),
                   HOME=os.path.join(work, "home"), QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                   PATH=os.path.join(work, "bin") + os.pathsep + os.environ["PATH"])
        env.pop("XDG_SESSION_TYPE", None)
        try:
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "--child", name], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180)
            out, rc = r.stdout, r.returncode
        except subprocess.TimeoutExpired as e:
            out, rc = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), -1
        finally:
            self.kill_runs(os.path.join(work, "state"))
            shutil.rmtree(work, ignore_errors=True)
        if rc != 0:
            lines = [l for l in out.splitlines() if l.strip()]
            self.fail("%s failed (exit %s):\n%s" % (name, rc, "\n".join(lines[-25:])))

    @staticmethod
    def kill_runs(state_dir):
        """Whatever a failed test left running."""
        try:
            with open(os.path.join(state_dir, "status")) as f:
                pid = dict(l.strip().split("=", 1) for l in f if "=" in l).get("pid", "")
            if pid.isdigit() and int(pid) > 1:
                os.kill(int(pid), signal.SIGKILL)
        except (OSError, ValueError):
            pass


def _make(name):
    return lambda self: self.run_test(name)


for _name in TESTS:
    setattr(Behaviour, "test_" + _name, _make(_name))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        sys.exit(child(sys.argv[2]))
    unittest.main(verbosity=1)
