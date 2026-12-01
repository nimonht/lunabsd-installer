"""The LunaBSD installer window: QML pages (installer/qml) over install.sh.

Runs as the live user; whatever needs root (install.sh, luna-wifi,
restarting) goes through doas, which the live system allows without a
password. Nothing here decides how to install: install.sh does, from the
answers file this writes.
"""

import argparse
import functools
import json
import os
import platform
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request

from PyQt6.QtCore import (PYQT_VERSION_STR, QMetaType, QObject, QProcess, QTimer, QUrl, pyqtProperty,
                          pyqtSignal, pyqtSlot, qInstallMessageHandler, qVersion)
from PyQt6.QtGui import QGuiApplication, QIcon
from PyQt6.QtQml import QJSValue, QQmlApplicationEngine
from PyQt6.QtQuick import QQuickWindow

from . import backend
from . import demo as demo_data

REPO = backend.REPO
INSTALL_SH = os.path.join(REPO, "install.sh")
WIFI = shutil.which("luna-wifi") or os.path.join(backend.INSTALLER, "luna-wifi")
LIVE_STATE = "/var/run/luna-live"
# install.sh's whole log. (LUNA_INSTALL_LOG: for tests.)
LOG_FILE = os.environ.get("LUNA_INSTALL_LOG") or "/tmp/freebsd-install.log"

POLL_MS = 500            # how often the state directory of the run is read
LOG_UPDATE_MS = 250      # the log view changes at most this often
LOG_KEEP = 10000         # lines of the run kept for "the whole log"
LOG_SHOWN = 300          # lines the log view shows
END_WAIT_TICKS = 10      # a run that says it ended may take this many polls to be gone
NET_WATCH_MS = 3000      # after Wi-Fi connected: check the internet this often...
NET_WATCH_S = 45         # ...for this long
# the last finished run a window showed (a window opened later shows a run
# that ended while no window was open: its last page has the Secure Boot code)
SHOWN_FILE = os.path.join(os.path.expanduser("~"), ".cache", "luna-installer", "shown-run")
PROBE_RETRIES = 8        # a probe that met the end of an installation tries again

# Errors the guard and the excepthook have caught (--screenshots fails on any).
FAULTS = []


def guarded(fn):
    """Wrap a slot so that an error in it shows a notice (and a traceback on
    stderr) instead of ending the program: PyQt6 aborts on an exception that
    nothing catches. Use under @pyqtSlot. Never prints the arguments: they
    can be passwords."""
    @functools.wraps(fn)
    def wrapper(self, *args):
        try:
            return fn(self, *args)
        except Exception:
            self._fault(fn.__name__)
    return wrapper


def slot_results_work():
    """False when this PyQt6/Qt pair registers every pyqtSlot(result=...) as
    returning void, so QML gets undefined from it (PyQt6 6.11.0 with Qt 6.11.2
    or newer: PyQt6 carries an older copy of Qt's private QMetaMethodBuilder
    layout). Installer has no such slot;
    this tells that the workaround is needed."""
    class Probe(QObject):
        @pyqtSlot(str, result=str)
        def probe(self, s):
            return s
    try:
        mo = Probe.staticMetaObject
        i = mo.indexOfMethod("probe(QString)")
        return i >= 0 and mo.method(i).returnType() == QMetaType.Type.QString.value
    except Exception:
        return True       # cannot tell: say nothing


def report_void_slot_results():
    """One line on stderr (it lands in the live report) when this PyQt6/Qt
    pair drops the results of slots; nothing when all is well."""
    if not slot_results_work():
        print("luna-installer: PyQt6 %s with Qt %s registers slot results as void (worked around)"
              % (PYQT_VERSION_STR, qVersion()), file=sys.stderr)


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _write_shown(run_id):
    """Note that a window showed this run's end (see SHOWN_FILE)."""
    try:
        os.makedirs(os.path.dirname(SHOWN_FILE), exist_ok=True)
        with open(SHOWN_FILE, "w", encoding="utf-8") as f:
            f.write(run_id + "\n")
    except OSError:
        pass          # (then a window opened later shows the end once more)


def sentence(text):
    """A message as a sentence: its first letter in capitals, the rest as it is."""
    return text[:1].upper() + text[1:]


class Installer(QObject):
    probeChanged = pyqtSignal()
    networkChanged = pyqtSignal()
    wifiChanged = pyqtSignal()
    progressChanged = pyqtSignal()
    logChanged = pyqtSignal()
    installFinished = pyqtSignal(bool, str)
    notice = pyqtSignal(str)
    installStateChanged = pyqtSignal()
    installErrorChanged = pyqtSignal()
    resultChanged = pyqtSignal()
    runChanged = pyqtSignal()
    quietChanged = pyqtSignal()
    leftoverChanged = pyqtSignal()
    cleanupChanged = pyqtSignal()
    stopAsked = pyqtSignal()          # something wanted to end the program while installing
    _netResult = pyqtSignal(int)

    def __init__(self, mode="install", demo=False):
        super().__init__()
        self._mode = mode
        self._demo = demo
        self._distro = backend.read_distro()
        self._langs, self._layouts = backend.read_wizard_tables()
        self._zones = backend.read_timezones()
        self._reserved = backend.system_users()
        # What QML may ask evaluate() for (by name); see evaluate().
        self._checks = {
            "checkFullname": backend.check_fullname,
            "checkUsername": lambda s: backend.check_username(s, self._reserved),
            "checkHostname": backend.check_hostname,
            "checkPassword": backend.check_password,
            "strength": backend.password_strength,
            "isAscii": backend.is_ascii_printable,
            "suggestUsername": backend.suggest_username,
            "mokCode": backend.mok_code,
            "withoutMok": backend.drop_mok,
        }
        self._faulted = set()
        self._faultsSeen = set()
        self._probe = {}
        self._secureBoot = backend.secureboot_summary({}, self._distro["DISTRO_NAME"])
        self._defaultDisk = ""
        self._bootPlaces = {}
        self._probing = False
        self._probed = False       # a probe has answered (the disks are known)
        self._probeQueued = False  # a probe asked for while one ran: one more after it
        self._probeError = ""
        self._online = -1          # -1 unknown, 0 offline, 1 online
        self._checking = False
        self._recheck = False      # asked again while a check was running
        self._netSeq = 0           # counts what changed the network state
        self._probeMark = 0        # (its value when the probe started)
        self._probeRetries = 0
        self._wifiSsid = ""        # the network Wi-Fi connected to, until online
        self._watchEnd = 0.0
        self._netWatch = QTimer(self)
        self._netWatch.timeout.connect(self._watchTick)
        self._wifi = []
        self._wifiBusy = False
        self._wifiError = ""
        self._wifiState = ""
        self._wifiCountry = ""
        self._state = "idle"       # idle, running, stopping, done, failed
        self._installError = ""
        self._resultDetails = ""
        self._resultMok = ""
        self._progress = backend.Progress()
        self._log = []
        self._procs = set()
        self._tmp = None
        # the installation run (see the install section)
        self._source = None        # backend.RunDir (demo.DemoRun) while a run is followed
        self._nonce = ""           # of the start this program made, until the run shows it
        self._runId = ""
        self._lastRunId = ""       # the run that ended last (a probe that still sees its lock is ignored)
        self._attached = False
        self._seeking = False      # looking for a run that holds the lock (not started by this window)
        self._waitSince = 0.0
        self._endTicks = self._deadTicks = self._noStatus = 0
        self._stopRequested = self._stopWanted = False
        self._stopFailed = False   # --stop gave up: the page offers Stop again
        self._startedAt = 0.0      # (wall clock) when this window started the run; 0: not started here
        self._runMode = self._runDisk = self._runCleaning = ""
        self._refusedWhy = ""      # this window's start was refused (another run held the lock)
        self._notLive = ""         # a run the lock was held for that was not found running
        self._lastOutput = time.monotonic()
        self._quiet = 0
        self._resultCleanup = self._resultLogTail = self._resultLogFull = ""
        self._leftover = {}
        self._cleanupBusy = False
        self._cleanupReport = []
        self._stale = []
        self._pollTimer = QTimer(self)
        self._pollTimer.timeout.connect(self._tick)
        self._logTimer = QTimer(self)
        self._logTimer.setSingleShot(True)
        self._logTimer.timeout.connect(self._logUpdate)
        self._lastLogUpdate = 0.0
        self._liveReason = _read(LIVE_STATE + "/reason")
        if demo and mode == "kiosk" and not self._liveReason:
            self._liveReason = "virtual machines (qemu) have no 3D/KMS graphics driver on FreeBSD"
        self._netResult.connect(self._setOnline)
        # LUNA_NO_DOAS=1 is for tests only: no doas, and install.sh started in the
        # background by sh (daemon(8) is FreeBSD's)
        self._testing = os.environ.get("LUNA_NO_DOAS") == "1"
        self.shutdownAsked = ""
        self._asRoot = [] if os.geteuid() == 0 or self._testing else ["doas"]

    # ------------------------------------------------------------ helpers --

    def _fault(self, where, quiet=False):
        """An error was caught in `where` (a slot's name): the traceback to
        stderr, and one notice per place, so a binding that fails again and
        again does not open one message after another."""
        first = where not in self._faultsSeen
        self._faultsSeen.add(where)
        if first:                      # (the timer that polls the run would say it twice a second)
            print("luna-installer: an error in %s:\n%s" % (where, traceback.format_exc()), file=sys.stderr)
            FAULTS.append(where)
        if quiet or where in self._faulted:
            return
        self._faulted.add(where)
        self.notice.emit("Something went wrong inside the installer. You can carry on, but if a button does "
                         "nothing, close the installer and start it again. (Details are in its terminal output.)")

    def _run(self, args, done, stdin=None):
        """Start a process; done(exit_code, output) when it ends: once, also
        when the program cannot be started (code -1, output says why) or
        crashes."""
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._procs.add(p)
        ended = []

        def end(code, out):
            if ended:
                return
            ended.append(True)
            self._procs.discard(p)
            p.deleteLater()
            done(code, out)

        def finished(code, status):
            out = bytes(p.readAll()).decode("utf-8", "replace")
            if status == QProcess.ExitStatus.CrashExit:
                out = out.rstrip() + ("\n" if out.strip() else "") + "%s stopped unexpectedly." % os.path.basename(args[0])
                code = code or -1
            end(code, out)

        def failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                end(-1, "Could not start %s (%s)." % (os.path.basename(args[0]), p.errorString()))
        p.finished.connect(finished)
        p.errorOccurred.connect(failed)
        p.start(args[0], args[1:])
        if stdin is not None:
            p.write(stdin.encode())
            p.closeWriteChannel()
        return p

    # ----------------------------------------------------------- constants --

    @pyqtProperty("QVariant", constant=True)
    def distro(self):
        return self._distro

    @pyqtProperty(str, constant=True)
    def mode(self):
        return self._mode

    @pyqtProperty(bool, constant=True)
    def demo(self):
        return self._demo

    @pyqtProperty("QVariant", constant=True)
    def languages(self):
        return self._langs

    @pyqtProperty("QVariant", constant=True)
    def layouts(self):
        return self._layouts

    @pyqtProperty("QVariant", constant=True)
    def timezones(self):
        return self._zones

    @pyqtProperty(str, constant=True)
    def liveReason(self):
        return self._liveReason

    @pyqtProperty(str, constant=True)
    def logoUrl(self):
        return QUrl.fromLocalFile(os.path.join(REPO, "branding", "lunabsd-logo.svg")).toString()

    # What a language brings along (Main.qml setLanguage looks them up).
    @pyqtProperty("QVariant", constant=True)
    def langZones(self):
        return backend.LANG_ZONES

    @pyqtProperty("QVariant", constant=True)
    def langLayouts(self):
        return backend.LANG_LAYOUTS

    @pyqtProperty("QVariant", constant=True)
    def langIms(self):
        return backend.LANG_IMS

    @pyqtProperty("QVariant", constant=True)
    def nonLatinLayouts(self):
        """Layouts that cannot type Latin letters: the live session adds US English."""
        return sorted(backend.NON_LATIN_LAYOUTS)

    @pyqtProperty(str, constant=True)
    def logFile(self):
        return LOG_FILE

    # --------------------------------------------------------------- probe --

    @pyqtProperty("QVariant", notify=probeChanged)
    def probe(self):
        return self._probe

    @pyqtProperty(bool, notify=probeChanged)
    def probing(self):
        return self._probing

    @pyqtProperty(bool, notify=probeChanged)
    def probed(self):
        """A probe has answered: until then, nothing is known about the disks
        (not "no disk")."""
        return self._probed

    @pyqtProperty(str, notify=probeChanged)
    def probeError(self):
        return self._probeError

    # Derived from the probe once, in _probeDone (properties, not slots).
    @pyqtProperty("QVariant", notify=probeChanged)
    def secureBootInfo(self):
        """{status, short, text}: what happens with Secure Boot, in words."""
        return self._secureBoot

    @pyqtProperty(str, notify=probeChanged)
    def defaultDiskName(self):
        return self._defaultDisk

    @pyqtProperty("QVariant", notify=probeChanged)
    def bootPlacesByDisk(self):
        """disk -> where the new system can be started from, in words."""
        return self._bootPlaces

    @pyqtProperty("QVariant", notify=probeChanged)
    def staleDisks(self):
        """What an installation that did not finish left, per disk: [{disk, descr,
        gb, parts, unknown}] (see backend.stale_by_disk)."""
        return self._stale

    @pyqtSlot()
    @guarded
    def startProbe(self):
        if self.installing:
            return
        if self._probing:
            # (one more when it ends: what is asked for now may change what it finds)
            self._probeQueued = True
            return
        self._probing, self._probeError = True, ""
        self._probeMark = self._netSeq
        self.probeChanged.emit()
        if self._demo:
            QTimer.singleShot(demo_data.probe_ms(), lambda: self._probeDone(0, demo_data.probe_text()))
            return
        self._run(self._asRoot + ["/bin/sh", INSTALL_SH, "--probe"], self._probeDone)

    def _probeDone(self, code, out):
        self._probing = False
        if self._probeQueued:
            self._probeQueued = False
            self.startProbe()
            return
        p = backend.parse_probe(out)
        if p["busy"]:
            self._probeBusy(p["busy"])
            return
        self._probeRetries = 0
        if code != 0:
            # whatever it printed before stopping cannot be trusted: no disk is offered
            self._probeError = backend.probe_error(code, out)
            p.update(disks=[], boot={}, other={}, stale=[])
        self._probed = True
        name = self._distro["DISTRO_NAME"]
        self._secureBoot = backend.secureboot_summary(p["secureboot"], name)
        self._defaultDisk = backend.default_disk(p["disks"], p["min_gb"])
        self._bootPlaces = {n: backend.boot_places(p["boot"].get(n, {}), name)
                            for n in [d["name"] for d in p["disks"]] + list(p["boot"])}
        self._stale = backend.stale_by_disk(p["stale"], p["disks"])
        self._probe = p
        # The probe measured the internet when it started. A check of its own
        # that finished since, or Wi-Fi that connected, is newer: it stands.
        if p.get("net") is not None and self._netSeq == self._probeMark:
            self._online = 1 if p["net"] else 0
            self.networkChanged.emit()
        self.probeChanged.emit()

    def _probeBusy(self, busy):
        """The probe met an installation (it says only that): the facts of the
        computer are not measured now, what was known stays."""
        if self.installing:
            self.probeChanged.emit()
            return
        if not busy["run"] or busy["run"] in (self._lastRunId, self._notLive):
            # the run that has just ended still holds its lock for a moment; or the
            # lock is not an installation's (a clean-up), or not one found running
            if self._probeRetries < PROBE_RETRIES:
                self._probeRetries += 1
                self._probing = True
                QTimer.singleShot(1000, self._probeAgain)
            else:
                self._probeError = "An installation program is still running. Wait a moment, then try again."
        else:
            self._attachRunning()
        self.probeChanged.emit()

    def _probeAgain(self):
        self._probing = False
        self.startProbe()

    # ------------------------------------------------------------- network --

    @pyqtProperty(int, notify=networkChanged)
    def online(self):
        return self._online

    @pyqtProperty(bool, notify=networkChanged)
    def checkingNetwork(self):
        return self._checking

    def _setOnline(self, v):
        """A check of the internet has finished."""
        if self._recheck:
            # it was asked for again while this one ran (Wi-Fi connected, say):
            # this answer is out of date, the new one counts
            self._recheck = False
            self._measure()
            return
        self._netSeq += 1
        self._online, self._checking = v, False
        if v == 1:
            self._netWatch.stop()
            if self._wifiSsid and self._wifiState.startswith("Connected to"):
                self._wifiState = "Connected to %s" % self._wifiSsid
                self.wifiChanged.emit()
        self.networkChanged.emit()

    @pyqtSlot()
    @guarded
    def checkNetwork(self):
        if self._checking:
            self._recheck = True      # once more when this one is done, not dropped
            return
        self._checking = True
        self.networkChanged.emit()
        self._measure()

    def _measure(self):
        """Look whether the internet works; _setOnline(1 or 0) when done."""
        if self._demo:
            v = 1 if demo_data.STATE["online"] else 0          # as it is now
            QTimer.singleShot(800, lambda: self._setOnline(v))
            return
        url = "https://download.freebsd.org/releases/"
        if platform.system() == "FreeBSD":
            # fetch(1): the same trust store and proxy settings as install.sh
            self._run(["fetch", "-q", "-T", "10", "-o", "/dev/null", url],
                      lambda code, _out: self._setOnline(1 if code == 0 else 0))
            return

        def worker():
            try:
                urllib.request.urlopen(url, timeout=10).close()
                self._netResult.emit(1)
            except Exception:
                self._netResult.emit(0)
        threading.Thread(target=worker, daemon=True).start()

    def _watchNetwork(self):
        """After Wi-Fi connected: the address may take a while. Look every few
        seconds, for a while, until the internet is there."""
        self._watchEnd = time.monotonic() + NET_WATCH_S
        self.checkNetwork()
        self._netWatch.start(NET_WATCH_MS)

    def _watchTick(self):
        if self._online == 1:
            self._netWatch.stop()
        elif time.monotonic() >= self._watchEnd:
            self._netWatch.stop()
            self._wifiState = ""
            self._wifiError = ("Connected to %s, but the internet cannot be reached yet. Choose Check again in a "
                               "moment, or try another network." % self._wifiSsid)
            self.wifiChanged.emit()
        elif not self._checking:
            self.checkNetwork()

    @pyqtProperty("QVariant", notify=wifiChanged)
    def wifiNetworks(self):
        return self._wifi

    @pyqtProperty(bool, notify=wifiChanged)
    def wifiBusy(self):
        return self._wifiBusy

    @pyqtProperty(str, notify=wifiChanged)
    def wifiError(self):
        return self._wifiError

    @pyqtProperty(str, notify=wifiChanged)
    def wifiState(self):
        return self._wifiState

    @pyqtProperty(str, notify=wifiChanged)
    def wifiCountry(self):
        """The Wi-Fi country in use (its channels), e.g. JP; "" when unknown."""
        return self._wifiCountry

    @pyqtSlot(str)
    @guarded
    def setWifiCountry(self, code):
        """Use this country's Wi-Fi channels (for when no access point
        announces the country), then search again."""
        code = code.strip().upper()
        if self._wifiBusy or not code:
            return
        self._wifiBusy, self._wifiError, self._wifiState = True, "", "Setting the Wi-Fi country to %s..." % code
        self.wifiChanged.emit()

        def done(rc, out):
            self._wifiBusy, self._wifiState = False, ""
            if rc != 0:
                msg = out.strip().splitlines()[-1] if out.strip() else "Could not set the Wi-Fi country."
                self._wifiError = sentence(msg.replace("luna-wifi: ", ""))
                self.wifiChanged.emit()
                return
            self._wifiCountry = code
            self.scanWifi()
        if self._demo:
            QTimer.singleShot(600, lambda: done(0, "country %s" % code))
            return
        self._run(self._asRoot + [WIFI, "country", code], done)

    @pyqtProperty(bool, notify=probeChanged)
    def hasWifiCard(self):
        return any(r["text"].startswith("Wi-Fi:") and r["status"] == "OK"
                   for r in self._probe.get("report", []))

    @pyqtSlot()
    @guarded
    def scanWifi(self):
        if self._wifiBusy:
            return
        self._wifiBusy, self._wifiError = True, ""
        self.wifiChanged.emit()
        if self._demo:
            QTimer.singleShot(900, lambda: self._scanDone(0, demo_data.WIFI_SCAN))
            return
        self._run(self._asRoot + [WIFI, "scan"], self._scanDone)

    def _countryRead(self, code, out):
        if code == 0 and out.strip():
            self._wifiCountry = out.strip().splitlines()[-1]
            self.wifiChanged.emit()

    def _scanDone(self, code, out):
        nets = []
        for line in out.splitlines():
            f = line.split("\t")
            if len(f) == 3 and f[0].lstrip("-").isdigit():
                nets.append({"signal": int(f[0]), "security": f[1], "ssid": f[2]})
        self._wifi = nets
        self._wifiBusy = False
        if code != 0:
            self._wifiError = out.strip().splitlines()[-1] if out.strip() else "Scanning failed."
        self.wifiChanged.emit()
        if not self._demo:
            # (after the scan: both may have to make the Wi-Fi interface)
            self._run(self._asRoot + [WIFI, "country"], self._countryRead)

    @pyqtSlot(str, str)
    @guarded
    def connectWifi(self, ssid, password):
        if self._wifiBusy or not ssid:
            return
        self._wifiBusy, self._wifiError, self._wifiState = True, "", "Connecting to %s..." % ssid
        self._wifiSsid = ""
        self._netWatch.stop()
        self.wifiChanged.emit()

        def done(code, out):
            self._wifiBusy = False
            if code == 0:
                # connected; the address (and the internet) may still be on its way
                self._wifiSsid = ssid
                self._wifiState = "Connected to %s, waiting for an address..." % ssid
                self._netSeq += 1          # newer than any check of the computer that began before
                self._watchNetwork()
            else:
                self._wifiState = ""
                msg = out.strip().splitlines()[-1] if out.strip() else "Could not connect."
                self._wifiError = sentence(msg.replace("luna-wifi: ", ""))
            self.wifiChanged.emit()
        if self._demo:
            def fake():
                if not demo_data.connect_ok():
                    done(1, "luna-wifi: could not connect to %s: check the password, or come closer to the access point" % ssid)
                    return
                if demo_data.address_ms() > 0:
                    QTimer.singleShot(demo_data.address_ms(), lambda: demo_data.STATE.update(online=True))
                else:
                    demo_data.STATE["online"] = True
                done(0, "")
            QTimer.singleShot(1200, fake)
            return
        self._run(self._asRoot + [WIFI, "connect", ssid], done, stdin=password + "\n")

    # ------------------------------------------------------------ keyboard --

    @pyqtSlot(str)
    @guarded
    def setKeyboard(self, xkb):
        """Use this layout in the live session now, so passwords are typed
        as they will be at the login screen. Layouts that cannot type Latin
        letters come with US English and Alt+Shift to switch."""
        if self._demo or self._testing:
            return
        layout, variant, options = backend.live_keyboard(xkb)
        if os.environ.get("XDG_SESSION_TYPE") == "wayland" and shutil.which("kwriteconfig6"):
            # one process, one call after the other: separate ones would race
            # on the same file. (The values are arguments, never shell text.)
            key = "kwriteconfig6 --file kxkbrc --group Layout --key"
            script = ('%s LayoutList "$1" && %s VariantList "$2" && %s Options "$3" && '
                      '%s ResetOldOptions true && %s Use true; '
                      'dbus-send --session --type=signal /Layouts org.kde.keyboard.reloadConfig') % ((key,) * 5)
            QProcess.startDetached("sh", ["-c", script, "sh", layout, variant, options])
        elif shutil.which("setxkbmap"):
            args = ["-layout", layout, "-variant", variant, "-option", ""]
            if options:
                args += ["-option", options]
            QProcess.startDetached("setxkbmap", args)

    # ---------------------------------------------------------- validation --

    @pyqtSlot(str, "QVariantList", QJSValue)
    @guarded
    def evaluate(self, name, args, out):
        """The one way QML asks a question of Python: evaluate("name", [args], out)
        puts the answer, as JSON text, in out.json (Main.qml's ask() reads it).
        Only the functions in self._checks can be asked. A slot returning
        its answer would be simpler, but PyQt6 6.11.0 with Qt 6.11.2 and newer
        registers every pyqtSlot(result=...) as void: QML gets undefined.
        Never log args: they can be passwords."""
        fn = self._checks.get(name)
        if fn is None:
            return
        try:
            result = fn(*["" if a is None else str(a) for a in args])
            out.setProperty("json", QJSValue(json.dumps(result)))
        except Exception:
            self._fault("evaluate(%s)" % name, quiet=True)

    # ------------------------------------------------------------- install --
    # The installation is install.sh, started apart from this window (daemon),
    # so that closing or losing the window does not touch it. It keeps a state
    # directory (backend.RunDir: status, out, result); a timer reads it and
    # this window shows what it finds. The demo has a made-up run with the
    # same methods (demo.DemoRun), so the same code follows both.

    @pyqtProperty(bool, notify=progressChanged)
    def installing(self):
        return self._state in ("running", "stopping")

    @pyqtProperty(str, notify=installStateChanged)
    def installState(self):
        """idle, running, stopping, done or failed (also: stopped, or crashed)."""
        return self._state

    @pyqtProperty(str, notify=installErrorChanged)
    def installError(self):
        """Why the last attempt to start was refused, or ""."""
        return self._installError

    @pyqtProperty(str, notify=resultChanged)
    def resultDetails(self):
        """What the finished (or failed) installation says, for the last page."""
        return self._resultDetails

    @pyqtProperty(str, notify=resultChanged)
    def resultMok(self):
        """The code MokManager asks for at the first start (Secure Boot), or ""."""
        return self._resultMok

    @pyqtProperty(str, notify=resultChanged)
    def resultCleanup(self):
        """What became of the disk when the installation did not finish."""
        return self._resultCleanup

    @pyqtProperty(str, notify=resultChanged)
    def resultLogTail(self):
        """The end of install.sh's log, when the installation did not finish."""
        return self._resultLogTail

    @pyqtProperty(str, notify=resultChanged)
    def resultLogFull(self):
        """More of the log (the last 3000 lines), on demand."""
        return self._resultLogFull

    @pyqtProperty(str, notify=runChanged)
    def runMode(self):
        """erase or alongside: how the run installs ("" when not known)."""
        return self._runMode

    @pyqtProperty(str, notify=runChanged)
    def runDisk(self):
        return self._runDisk

    @pyqtProperty(str, notify=runChanged)
    def runCleaning(self):
        """While the run removes what it made: "stop" (it was stopped) or
        "failure" (a problem ended it); else ""."""
        return self._runCleaning

    @pyqtProperty(str, notify=runChanged)
    def stopWording(self):
        """What stopping does, for this way of installing."""
        return backend.stop_wording(self._runMode)

    @pyqtProperty(int, notify=quietChanged)
    def quietMinutes(self):
        """Minutes since the installation last printed something."""
        return self._quiet

    @pyqtProperty(float, notify=progressChanged)
    def fraction(self):
        return self._progress.fraction

    @pyqtProperty(str, notify=progressChanged)
    def stepTitle(self):
        return self._progress.title

    @pyqtProperty(str, notify=progressChanged)
    def stepDetail(self):
        return self._progress.detail

    @pyqtProperty(str, notify=logChanged)
    def logText(self):
        """The last lines of what the installation printed."""
        return "\n".join(self._log[-LOG_SHOWN:])

    @pyqtProperty(str, notify=logChanged)
    def fullLogText(self):
        """Everything it printed (up to the last LOG_KEEP lines)."""
        return "\n".join(self._log)

    def _setState(self, state):
        if state != self._state:
            self._state = state
            self.progressChanged.emit()
            self.installStateChanged.emit()

    def _setInstallError(self, text):
        if text != self._installError:
            self._installError = text
            self.installErrorChanged.emit()

    def _setQuiet(self, minutes):
        if minutes != self._quiet:
            self._quiet = minutes
            self.quietChanged.emit()

    def _setRun(self, mode=None, disk=None, cleaning=None):
        changed = False
        if cleaning is not None and cleaning != self._runCleaning:
            self._runCleaning, changed = cleaning, True
        if mode is not None and mode != self._runMode:
            self._runMode, changed = mode, True
        if disk is not None and disk != self._runDisk:
            self._runDisk, changed = disk, True
        if changed:
            self.runChanged.emit()

    def _reject(self, text):
        """The installation was not started: say why (every time)."""
        self._setInstallError(text)
        self.notice.emit(text)

    def _logLines(self, count):
        """The end of install.sh's log (its own file; else what it printed here)."""
        lines = self._source.log_lines(count) if self._source and self._logIsThisRuns() else []
        return lines or self._log[-count:]

    def _logIsThisRuns(self):
        """install.sh empties its log when a run starts: a log older than this
        window's start is an earlier run's (this one never got that far)."""
        if not self._startedAt:
            return True
        try:
            return os.path.getmtime(LOG_FILE) >= self._startedAt - 2
        except OSError:
            return False

    def _finish(self, ok, text, cleanup=""):
        """The installation ended. The pieces the last page shows are ready
        before the state changes: it needs no question to Python."""
        if self._state in ("done", "failed"):
            return
        self._pollTimer.stop()
        self._cleanup_tmp()
        # (a run that never showed itself is not "the run that just ended": should
        # it start late after all, the next probe meets its lock and follows it)
        if self._runId:
            self._lastRunId = self._runId
            _write_shown(self._runId)
        self._resultMok = backend.mok_code(text) if ok else ""
        self._resultDetails = backend.drop_mok(text) if ok else text
        self._resultCleanup = "" if ok else cleanup
        self._resultLogTail = "" if ok else "\n".join(self._logLines(40))
        self._resultLogFull = "" if ok else "\n".join(self._logLines(3000))
        self.resultChanged.emit()
        self._setState("done" if ok else "failed")
        self.installFinished.emit(ok, self._resultDetails)

    @pyqtSlot()
    @guarded
    def resetInstall(self):
        """After the last page (done or failed): ready for another attempt."""
        if self._state in ("done", "failed"):
            self._resultDetails = self._resultMok = self._resultCleanup = ""
            self._resultLogTail = self._resultLogFull = ""
            self.resultChanged.emit()
            self._setInstallError("")
            self._source = None
            self._setState("idle")

    def _feedLines(self, lines):
        for line in lines:
            self._log.append(line)
            self._progress.feed(line)
        if lines:
            self._lastOutput = time.monotonic()
            self._setQuiet(0)
        del self._log[:-LOG_KEEP]
        self.progressChanged.emit()
        # the log view changes at most a few times a second
        wait = self._lastLogUpdate + LOG_UPDATE_MS / 1000 - time.monotonic()
        if wait <= 0:
            self._logUpdate()
        elif not self._logTimer.isActive():
            self._logTimer.start(int(wait * 1000) + 1)

    def _logUpdate(self):
        self._lastLogUpdate = time.monotonic()
        self.logChanged.emit()

    def _cleanup_tmp(self):
        # the answers file has the passwords in it
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None

    def close(self):
        """The program ends: nothing of the answers stays behind."""
        self._cleanup_tmp()

    def _resetRun(self):
        self._progress = backend.Progress()
        self._log = []
        self._resultDetails = self._resultMok = self._resultCleanup = ""
        self._resultLogTail = self._resultLogFull = ""
        self.resultChanged.emit()
        self._attached, self._runId, self._seeking = False, "", False
        self._endTicks = self._deadTicks = self._noStatus = 0
        self._stopRequested = self._stopWanted = self._stopFailed = False
        self._startedAt = 0.0
        self._refusedWhy = ""
        self._setRun(mode="", disk="", cleaning="")
        self._lastOutput = time.monotonic()
        self._setQuiet(0)
        self.progressChanged.emit()
        self._logUpdate()

    @pyqtSlot("QVariant")
    @guarded
    def startInstall(self, answers):
        """Write the answers file and start install.sh. Nothing is returned:
        installState becomes "running" when it started; if not, installError
        says why and a notice opens."""
        if self._state != "idle":
            self._reject("The installation is already running." if self.installing
                         else "The installation has ended: go back to the summary first.")
            return
        if self._cleanupBusy:
            self._reject("Wait until the unfinished installation has been removed, then start again.")
            return
        self._setInstallError("")
        if hasattr(answers, "toVariant"):
            answers = answers.toVariant()
        answers = dict(answers or {})
        try:
            text = backend.build_answers(answers)
        except (ValueError, TypeError) as e:
            self._reject(str(e) if isinstance(e, ValueError) else "The answers could not be read.")
            return
        nonce = secrets.token_hex(8)
        conf = ""
        if not self._demo:
            try:
                self._tmp = tempfile.mkdtemp(prefix="luna-installer-")
                conf = os.path.join(self._tmp, "answers.conf")
                fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
            except OSError as e:
                self._cleanup_tmp()
                self._reject("The installer could not save your answers for the installation (%s). "
                             "Is the disk or memory of the live system full?" % (e.strerror or "error"))
                return
        self._resetRun()
        self._setRun(mode=answers.get("mode") or "", disk=answers.get("disk") or "")
        self._nonce = nonce
        self._startedAt = time.time()
        self._waitSince = time.monotonic()
        # running only now: everything that could be refused is behind us (a
        # start that fails is told by _launched, or by the wait in _tick)
        self._setState("running")
        if self._demo:
            self._source = demo_data.DemoRun(nonce, self._runMode, self._distro)
        else:
            self._source = backend.RunDir(None, LOG_FILE)
            self._run(backend.launch_command(INSTALL_SH, conf, nonce, tuple(self._asRoot), daemon=not self._testing),
                      self._launched)
        self._pollTimer.start(POLL_MS)

    def _launched(self, code, out):
        """The command that starts install.sh (doas daemon) has ended: it only
        starts it, so a failure here (doas refused, no daemon) is the news."""
        if code != 0 and not self._attached and self._state in ("running", "stopping"):
            lines = [l.strip() for l in out.splitlines() if l.strip()]
            self._startFailed("The installation did not start: %s" % (lines[-1] if lines else "the program that starts it failed."))

    def _startFailed(self, cause):
        self._finish(False, cause, backend.cleanup_wording("none"))

    def _attachRunning(self):
        """An installation holds the lock that this window did not start (the
        window was closed or lost, or opened again): look for its run in the
        state directory and follow it. Only a run that is really going counts: a
        --cleanup holds the same lock, and the status of the run before it is
        still there. If no such run shows up, nothing changes."""
        if self._state != "idle" or self._seeking:
            return
        self._resetRun()
        self._source = backend.RunDir(None, LOG_FILE)
        self._nonce = ""
        self._seeking = True
        self._waitSince = time.monotonic()
        self._pollTimer.start(POLL_MS)

    @guarded
    def _tick(self):
        src = self._source
        if src is None or (self._state not in ("running", "stopping") and not self._seeking):
            self._pollTimer.stop()
            return
        now = time.monotonic()
        self._setQuiet(int((now - self._lastOutput) / 60))
        st = src.status()          # (the status first: when it says ended, `out` is complete)
        if not self._attached:
            self._tryAttach(st, src, now)
            if not self._attached:
                return
        self._follow(st, src)

    def _tryAttach(self, st, src, now):
        if self._nonce:
            if st.get("run") == self._nonce:
                self._attach(st)
                return
            why = src.refused(self._nonce)
            if why:
                # another installation holds the lock; it never read these answers
                self._cleanup_tmp()
                self._nonce = ""
                self._waitSince = now
                # a Stop pressed meanwhile was for this window's own start, not for the
                # installation it now follows: that one stops only when asked again
                self._stopWanted = self._stopRequested = False
                if self._state == "stopping":
                    self._setState("running")
                self._refusedWhy = sentence(why).rstrip(".")
                self.notice.emit("%s.\n\nThis window now follows that installation." % self._refusedWhy)
                return
        elif (st.get("state") in ("running", "stopping") and st.get("run") != self._lastRunId
              and backend.status_pid(st) > 0 and src.alive(backend.status_pid(st))):
            self._attach(st)
            return
        if now - self._waitSince > backend.START_WAIT_S:
            if self._seeking:
                # nothing running to follow after all: back to what the window was doing
                # (and the lock's run is not looked for again: a clean-up holds it)
                self._seeking = False
                self._notLive = st.get("run", "")
                self._pollTimer.stop()
                self._source = None
                self.startProbe()
            elif self._refusedWhy:
                # refused, and the run that held the lock is not one to follow (a clean-up)
                why = self._refusedWhy
                self._startFailed("The installation did not start: %s." % (why[:1].lower() + why[1:]))
            else:
                self._startFailed(backend.end_cause("notstarted", None, []))

    def _attach(self, st):
        self._attached, self._seeking = True, False
        self._runId = st.get("run", "")
        self._lastOutput = time.monotonic()
        if self._state == "idle":            # (found, not started by this window)
            self._setState("stopping" if st.get("state") == "stopping" else "running")
        if self._stopWanted:
            self._doStop()

    def _follow(self, st, src):
        lines = src.new_lines()
        if lines:
            self._feedLines(lines)
        self._setRun(mode=st.get("mode") or None, disk=st.get("disk") or None, cleaning=st.get("cleaning", ""))
        state = st.get("state", "")
        pid = backend.status_pid(st)
        if self._tmp and not os.path.exists(os.path.join(self._tmp, "answers.conf")):
            self._cleanup_tmp()                   # install.sh has read and deleted it
        if state in ("done", "failed", "stopped"):
            # ended: finished once its process is gone too (a moment at most)
            self._endTicks += 1
            if pid and src.alive(pid) and self._endTicks < END_WAIT_TICKS:
                return
            rest = src.new_lines(final=True)
            if rest:
                self._feedLines(rest)
            self._ended(st, src)
        elif state in ("running", "stopping"):
            self._noStatus = 0
            stopping = (state == "stopping" and not self._stopFailed) or self._stopRequested
            self._setState("stopping" if stopping else "running")
            if pid and not src.alive(pid):
                self._deadTicks += 1
                if self._deadTicks >= 2 and src.status().get("state", "") in ("running", "stopping"):
                    rest = src.new_lines(final=True)
                    if rest:
                        self._feedLines(rest)
                    self._finish(False, backend.end_cause("crashed", None, self._log),
                                 backend.cleanup_wording("", self._runMode))
            else:
                self._deadTicks = 0
        else:
            # nothing readable (the directory was cleared under us?)
            self._noStatus += 1
            if self._noStatus > 20:
                self._finish(False, backend.end_cause("crashed", None, self._log),
                             backend.cleanup_wording("", self._runMode))

    def _ended(self, st, src):
        state = st.get("state", "")
        name = self._distro["DISTRO_NAME"]
        if state == "done":
            # (the last block of the output when install.sh left no result)
            text = src.result() or "\n".join(l for l in self._log[-12:] if l.strip())
            self._finish(True, backend.result_details(text, name))
            return
        code = st.get("exit", "")
        cause = backend.end_cause("stopped" if state == "stopped" else "failed",
                                  int(code) if code.lstrip("-").isdigit() else None, self._log)
        self._finish(False, cause, backend.cleanup_wording(st.get("cleanup", ""), st.get("mode", self._runMode),
                                                           st.get("left", "")))

    # ---------------------------------------------------------------- stop --

    @pyqtSlot()
    @guarded
    def stopInstall(self):
        """The user chose Stop: install.sh --stop removes what the installation
        made (the page says "Stopping" until the run says it ended)."""
        if self._state != "running":
            return
        self._stopRequested, self._stopFailed = True, False
        self._setState("stopping")
        if self._attached:
            self._doStop()
        else:
            self._stopWanted = True          # as soon as install.sh shows itself

    def _doStop(self):
        self._stopWanted = False
        if self._demo:
            self._source.stop()
            return

        def done(code, out):
            word = out.strip().splitlines()[-1].strip() if out.strip() else ""
            if code != 0 and word != "not running":
                # it did not end in time (or the command did not start): still running.
                # The page offers Stop again (the run's status may still say stopping).
                self._stopRequested, self._stopFailed = False, True
                if self._state == "stopping":
                    self._setState("running")
                self.notice.emit("The installation has not stopped yet%s: it is in the middle of a step that has to "
                                 "end first. Try Stop again in a minute." % (" (" + word + ")" if word else ""))
        self._run(self._asRoot + ["/bin/sh", INSTALL_SH, "--stop"], done)

    # ------------------------------------------------------- left behind --

    @pyqtProperty("QVariant", notify=leftoverChanged)
    def leftover(self):
        """{disk, mode, run} when the last installation stopped without a trace
        of an end (power lost, killed), else {}."""
        return self._leftover

    @pyqtSlot()
    @guarded
    def clearLeftover(self):
        if self._leftover:
            self._leftover = {}
            self.leftoverChanged.emit()

    @pyqtProperty(bool, notify=cleanupChanged)
    def cleanupBusy(self):
        return self._cleanupBusy

    @pyqtProperty("QVariant", notify=cleanupChanged)
    def cleanupReport(self):
        """[{kind: removed|kept, text}] of the last removal."""
        return self._cleanupReport

    @pyqtSlot()
    @guarded
    def dismissCleanup(self):
        if self._cleanupReport:
            self._cleanupReport = []
            self.cleanupChanged.emit()

    @pyqtSlot(str)
    @guarded
    def cleanupDisk(self, disk):
        """Remove what an installation that did not finish left on this disk
        (install.sh --cleanup checks everything itself), then look again."""
        if self._cleanupBusy or self.installing or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,31}", disk or ""):
            return
        self._cleanupBusy, self._cleanupReport = True, []
        self.cleanupChanged.emit()
        from_offer = self._leftover.get("disk") == disk     # (the offer at the start closes meanwhile)

        def done(code, out):
            report = backend.parse_cleanup(out)
            if not report:
                lines = [re.sub(r"^ERROR:?\s*", "", l.strip()) for l in out.splitlines() if l.strip() and "\t" not in l]
                if code == 0 and not lines:
                    report = [{"kind": "removed", "text": "Nothing was left to remove."}]
                else:
                    report = [{"kind": "kept", "text": sentence(lines[-1]) if lines else "The cleanup did not finish (error code %d)." % code}]
            self._cleanupBusy, self._cleanupReport = False, report
            if from_offer:
                # asked for by the offer at the start (not on the Disk page, where the report shows)
                self._leftover = {}
                self.leftoverChanged.emit()
                self.notice.emit("\n".join(r["text"] for r in report))
            self.cleanupChanged.emit()
            self.startProbe()
        if self._demo:
            QTimer.singleShot(900, lambda: done(0, demo_data.cleanup_text()))
            return
        self._run(self._asRoot + ["/bin/sh", INSTALL_SH, "--cleanup", disk], done)

    @pyqtSlot()
    @guarded
    def startup(self):
        """The window opened: first, is an installation running already (this
        window was closed or lost, or it opened again)? Then the probe."""
        if self._demo or self.installing:
            self.startProbe()
            return
        asked = []

        def known(code, out):
            if asked:
                return
            asked.append(True)
            self._statusKnown(backend.parse_run_state(out if code == 0 else ""))
        QTimer.singleShot(8000, lambda: known(0, ""))      # (an install.sh that does not answer)
        self._run(self._asRoot + ["/bin/sh", INSTALL_SH, "--status"], known)

    def _statusKnown(self, run):
        kind = run["kind"]
        if kind == "busy":
            self._attachRunning()        # no probe: the run holds the computer
            return
        if run.get("run"):
            self._lastRunId = run["run"]
        if kind == "ended" and run.get("state") == "done" and run.get("run") and run["run"] != _read(SHOWN_FILE):
            if self._showEnded(run["run"]):
                return
        if kind == "crashed":
            info = backend.RunDir(None, LOG_FILE).status()
            if info.get("disk"):
                self._leftover = {"disk": info["disk"], "mode": info.get("mode", ""), "run": run["run"]}
                self.leftoverChanged.emit()
        self.startProbe()

    def _showEnded(self, run_id):
        """The installation finished while no window was open (this one was
        closed or lost): its last page, as if it had been followed to the end.
        (The state directory is in memory: it is this live session's run.)"""
        src = backend.RunDir(None, LOG_FILE)
        st = src.status()
        if st.get("run") != run_id or st.get("state") != "done":
            return False
        self._resetRun()
        self._source = src
        self._runId = run_id
        self._setRun(mode=st.get("mode") or "", disk=st.get("disk") or "")
        self._feedLines(src.new_lines(final=True))
        self._ended(st, src)
        self.startProbe()          # (for "Back": what the computer has now)
        return True

    # ----------------------------------------------------------------- log --

    def _wholeLog(self):
        lines = backend.tail_lines(LOG_FILE, 0, max_bytes=2 << 20) if not self._demo else []
        return "\n".join(lines or self._log)

    @pyqtSlot()
    @guarded
    def copyLog(self):
        QGuiApplication.clipboard().setText(self._wholeLog())

    @pyqtSlot()
    @guarded
    def saveLog(self):
        """The log into a file in the home folder of the live user."""
        path = os.path.join(os.path.expanduser("~"), time.strftime("luna-install-log-%Y%m%d-%H%M%S.txt"))
        head = "%s installer log (%s)\n%s\n\n" % (self._distro["DISTRO_NAME"], self._distro["DISTRO_VERSION"],
                                                  self._resultDetails)
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(head + self._wholeLog() + "\n")
        except OSError as e:
            self.notice.emit("The log could not be saved (%s)." % (e.strerror or "error"))
            return
        self.notice.emit("The log was saved as %s. Send it along when you ask for help." % path)

    # ---------------------------------------------------------------- misc --

    def _shutdown(self, flag, what):
        """Restart or power off; says so when the system refuses. The window
        stays: when it works, the system ends it. Never while installing."""
        if self.installing:
            self.stopAsked.emit()
            return
        if self._testing:
            self.shutdownAsked = flag        # tests never restart the computer they run on
            return
        if self._demo:
            QGuiApplication.quit()
            return

        def done(code, out):
            if code != 0:
                reason = out.strip().splitlines()[-1] if out.strip() else ""
                self.notice.emit("The computer could not be %s by the installer%s. Use the power button of the "
                                 "computer instead." % (what, " (" + reason + ")" if reason else ""))
        self._run(self._asRoot + ["/sbin/shutdown", flag, "now"], done)

    @pyqtSlot()
    @guarded
    def reboot(self):
        self._shutdown("-r", "restarted")

    @pyqtSlot()
    @guarded
    def poweroff(self):
        self._shutdown("-p", "turned off")

    @pyqtSlot()
    @guarded
    def openTerminal(self):
        for t in ("konsole", "xterm"):
            if shutil.which(t):
                ok, _pid = QProcess.startDetached(t, [])
                if not ok:
                    self.notice.emit("The terminal program could not be started.")
                return
        self.notice.emit("No terminal program is installed.")


def _install_excepthook(installer):
    """An exception nothing caught (a signal handler, a callback) would end the
    program: show a notice instead, and tell stderr."""
    def hook(etype, value, tb):
        print("".join(traceback.format_exception(etype, value, tb)), file=sys.stderr)
        FAULTS.append(etype.__name__)
        try:
            installer.notice.emit("Something went wrong inside the installer. You can carry on, but if a button "
                                  "does nothing, close the installer and start it again. "
                                  "(Details are in its terminal output.)")
        except Exception:
            pass
    sys.excepthook = hook


def main(argv=None):
    ap = argparse.ArgumentParser(prog="luna-installer", description="Install LunaBSD.")
    ap.add_argument("--welcome", action="store_true", help="start with 'Try or Install' (live desktop)")
    ap.add_argument("--kiosk", action="store_true", help="full screen, the only program on screen")
    ap.add_argument("--demo", action="store_true", help="made-up computer, nothing is changed")
    ap.add_argument("--screenshots", metavar="DIR", help="save a picture of every page and quit (with --demo)")
    args = ap.parse_args(argv)
    if args.screenshots:
        args.demo = True
    report_void_slot_results()

    # --screenshots is also the test that every page loads: any QML warning
    # (an unknown property, a binding loop...) makes it fail.
    qml_problems = []
    if args.screenshots:
        def handler(_mode, _context, message):
            print(message, file=sys.stderr)
            if "qml" in message.lower() or "file://" in message:
                qml_problems.append(message)
        qInstallMessageHandler(handler)

    # The Basic style: every control is drawn by installer/qml itself.
    os.environ["QT_QUICK_CONTROLS_STYLE"] = "Basic"
    app = QGuiApplication(sys.argv[:1])
    app.setApplicationName("luna-installer")
    app.setOrganizationName("LunaBSD")
    app.setDesktopFileName("luna-installer")
    app.setWindowIcon(QIcon(os.path.join(REPO, "branding", "lunabsd-logo.svg")))

    mode = "kiosk" if args.kiosk else ("welcome" if args.welcome else "install")
    installer = Installer(mode, args.demo)
    _install_excepthook(installer)
    app.aboutToQuit.connect(installer.close)
    # Ended from outside (the session ends, kill): leave as on a normal end, so
    # the answers file goes too. exit(), not quit(): quit() asks the window,
    # which refuses while an installation runs (that one goes on by itself).
    # Python runs signal handlers only between Qt's events: a timer gives it the chance.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda signum, _frame: app.exit(128 + signum))
    wake = QTimer()
    wake.timeout.connect(lambda: None)
    wake.start(500)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("installer", installer)
    engine.quit.connect(app.quit)
    engine.load(QUrl.fromLocalFile(os.path.join(backend.INSTALLER, "qml", "Main.qml")))
    if not engine.rootObjects():
        print("luna-installer: the user interface could not be loaded", file=sys.stderr)
        return 1
    root = engine.rootObjects()[0]
    findings = []
    if args.screenshots and isinstance(root, QQuickWindow):
        demo_data.take_screenshots(app, root, args.screenshots, installer, findings)
    rc = app.exec()
    if args.screenshots:
        findings += ["an error in " + f for f in FAULTS]
        for text in findings:
            print("luna-installer: " + text, file=sys.stderr)
        if qml_problems or findings:
            print("luna-installer: %d problem(s) with the user interface" % (len(qml_problems) + len(findings)),
                  file=sys.stderr)
            rc = rc or 1
    if args.screenshots and not rc and not demo_data.scenario():
        # the other situations, each in a program of its own (no state left over)
        for name in demo_data.SCENARIOS:
            env = dict(os.environ, LUNA_DEMO=name)
            r = subprocess.run([sys.executable, os.path.join(backend.INSTALLER, "luna-installer"),
                                "--screenshots", args.screenshots], env=env)
            if r.returncode != 0:
                print("luna-installer: the demo situation '%s' failed" % name, file=sys.stderr)
                rc = r.returncode
    return rc
