"""Made-up data for luna-installer --demo: a laptop with Windows on an NVMe
disk and a USB backup drive. Used for screenshots and tests on any OS;
nothing is read from or written to the real computer."""

import os
import time

from . import backend

# What the made-up computer does; tests change it (every key is optional):
#   online       the internet works (becomes true when Wi-Fi gets its address)
#   address_ms   how long after "connected" the Wi-Fi address takes
#   connect_ok   connecting to Wi-Fi works (False: a wrong password, say)
#   probe_ms     how long the check of the computer takes
#   cleaned      the unfinished installation has been removed
STATE = {"online": False}
TICK_MS = 40       # the demo installation prints a line this often
STOP_MS = 900      # and stopping takes this long


def scenario():
    """LUNA_DEMO=name picks a made-up situation ("" is the normal one); see
    SCENARIOS. luna-installer --screenshots shows each of them too."""
    return os.environ.get("LUNA_DEMO", "")


def probe_ms():
    return STATE.get("probe_ms") or (6000 if scenario() == "slow-probe" else 600)


def connect_ok():
    return STATE.get("connect_ok", scenario() != "offline")


def address_ms():
    return STATE.get("address_ms", 0)


def run_outcome():
    """How the made-up installation ends: done or failed."""
    return "failed" if scenario() == "fail" else "done"


GB = 1073741824
PROBE = "\n".join([
    "distro\tLunaBSD\t0.1",
    "hw\tHW_BOOT\tUEFI",
    "hw\tHW_VM\tnone",
    "hw\tHW_RAM_MB\t16046",
    "hw\tHW_DESKTOP\tyes",
    "hw\tHW_DESKTOP_WHY\t",
    "hw\tHW_GPU_PRIMARY\tintel",
    "hw\tHW_LAPTOP\tyes",
    "hw\tHW_VENDOR\tLENOVO",
    "hw\tHW_MODEL\tThinkPad T14 Gen 3",
    "hw\tHW_CPU\t12th Gen Intel(R) Core(TM) i7-1260P",
    "report\tOK\tArchitecture: amd64",
    "report\tOK\tFreeBSD 15.1-RELEASE",
    "report\tOK\tCPU: 12th Gen Intel(R) Core(TM) i7-1260P (16 threads)",
    "report\tOK\tMemory: 16 GB",
    "report\tOK\tFirmware: UEFI (installing next to Windows/Linux is possible)",
    "report\tOK\tGraphics: Alder Lake-P GT2 [Iris Xe Graphics] (i915kms)",
    "report\tOK\tDesktop: KDE Plasma and Hyprland can run on this machine",
    "report\tOK\tWi-Fi: Wi-Fi 6E AX211 160MHz (iwlwifi0)",
    "report\tOK\tAudio: Realtek ALC287 (Analog)",
    "report\tOK\tLaptop: battery and power management, hotkeys (acpi_ibm)",
    "report\tINFO\tSleep: suspend to RAM (S3) is available - test it once before relying on it",
    "report\tOK\tWebcam: Integrated Camera (webcamd)",
    "report\tWARN\tBluetooth: Intel AX211 Bluetooth - keyboards and mice can be paired by hand; Bluetooth audio is not supported",
    "report\tNO\tFingerprint reader: Synaptics FS7605 - not supported",
    "min_gb\t30",
    "bitlocker\tno",
    "secureboot\ton\tshim\t",
    "disk\tnda0\t%d\tSamsung SSD 980 PRO 1TB\tno\tWindows/data (2) EFI \tMicrosoft\t%d\tyes\t\tyes" % (1000 * GB, 238 * GB),
    "boot\tnda0\tnone\tno\tno\tno\tyes\tWindows Boot Manager\tWindows Boot Manager",
    "disk\tda0\t%d\tWD Elements 25A2\tyes\tWindows/data (1) \t\t0\tno\tthere is no EFI system partition on this disk\tyes" % (2000 * GB),
    "net\tno",
]) + "\n"



# What an installation that did not finish leaves (LUNA_DEMO=stale).
STALE = ["stale\tnda0\tnda0p5\t%d\tfbsd-zfs\tunfinished" % (98 * GB),
         "stale\tnda0\tnda0p6\t%d\tfbsd-swap\tempty" % (8 * GB)]


def probe_text():
    """What install.sh --probe prints, in the situation chosen by LUNA_DEMO."""
    if scenario() == "nodisk":
        return "\n".join(l for l in PROBE.splitlines() if l.split("\t")[0] not in ("disk", "boot")) + "\n"
    if scenario() == "stale" and not STATE.get("cleaned"):
        return PROBE + "\n".join(STALE) + "\n"
    return PROBE


def cleanup_text():
    """What install.sh --cleanup nda0 prints for the stale partitions."""
    STATE["cleaned"] = True
    return "".join("removed\t%s\t%s\n" % (f[2], f[3]) for f in (l.split("\t") for l in STALE))


WIFI_SCAN = "-38\twpa\tHome Network\n-55\twpa\tNeighbours 5G\n-71\topen\tCafe Guest\n-80\twpa\tDIRECT-printer\n"

RESULT = """%(DISTRO_NAME)s is installed.

Remove the USB stick and restart the computer.

Secure Boot stays on. Once, at the first start, a blue screen says
"Press any key to perform MOK management": press a key, choose
Enroll MOK, then Continue, then Yes, type this code and press Enter:

    40718263

then choose Reboot. (Missed it? It comes back at the next start.)
Start %(DISTRO_NAME)s from:
  - 'FreeBSD' in the firmware boot menu (F12, F11, F8 or Esc right after power-on)
  - %(DISTRO_NAME)s's own boot menu: 'Start Windows Boot Manager' (key L)"""


def install_lines():
    """What install.sh prints, shortened."""
    yield "==== Partitioning nda0 ===="
    yield "==== Creating the ZFS pool zroot ===="
    yield "==== Downloading and installing FreeBSD 15.1-RELEASE ===="
    for part in ("base", "kernel", "lib32"):
        yield "  -> downloading %s.txz" % part
        yield "  -> unpacking %s.txz" % part
    yield "  -> applying security patches (freebsd-update; can take 10 minutes)"
    for s in ("Configuring the new system", "Creating the user account",
              "Copying FreeBSD-setup into the new system", "Installing the desktop (the long part)"):
        yield "==== %s ====" % s
    for stage, _ in backend.STAGES:
        yield "==== %s ====" % stage
        n = 40 if stage == "kde" else 6
        for i in range(1, n + 1):
            yield "       [%d/%d] Fetching pkg-%s-%d.pkg" % (i, n, stage, i)
        for i in range(1, n + 1):
            yield "       [%d/%d] Installing pkg-%s-%d..." % (i, n, stage, i)
    yield "==== Making it bootable ===="
    yield "==== Finishing ===="


FAIL_AFTER = 60     # the installation that fails stops after this many lines


class DemoRun:
    """A made-up installation, followed the way the real one is: the same
    methods as backend.RunDir (status, new_lines, result, refused, alive,
    log_lines), driven by time instead of by install.sh. Nothing runs."""

    def __init__(self, nonce, mode, distro, outcome=None, clock=time.monotonic):
        self.nonce, self.mode, self.distro = nonce, mode, distro
        self.outcome = outcome or run_outcome()
        self.lines = list(install_lines())
        if self.outcome == "failed":
            self.lines = self.lines[:FAIL_AFTER] + ["ERROR: could not download the kernel (the connection was lost)"]
        self.clock = clock
        self.tick_ms = TICK_MS
        self.t0 = clock()
        self.stop_at = None
        self.cursor = 0

    def stop(self):
        """What install.sh --stop does: stopping, the unfinished partitions
        removed, stopped."""
        if self.stop_at is None:
            self.stop_at = self.clock()
            self.lines = self.lines[:self._available()] + ["Stopping the installation"] + (
                ["  removed the unfinished partition nda0p5", "  removed the unfinished partition nda0p6"]
                if self.mode == "alongside" else [])

    def _stopped(self):
        return self.stop_at is not None and (self.clock() - self.stop_at) * 1000 >= STOP_MS

    def _available(self):
        if self.stop_at is not None:
            return len(self.lines) if self._stopped() else min(self.cursor, len(self.lines))
        return min(int((self.clock() - self.t0) * 1000 / self.tick_ms), len(self.lines))

    def _ended(self):
        return self._stopped() or (self.stop_at is None and self._available() >= len(self.lines))

    def status(self):
        st = {"run": self.nonce, "pid": "1", "mode": self.mode, "disk": "nda0", "state": "running"}
        if self.stop_at is not None and not self._stopped():
            st["state"] = "stopping"
        elif self._stopped():
            st.update(state="stopped", exit="143", cleanup="complete" if self.mode == "alongside" else "erased")
        elif self._ended():
            if self.outcome == "failed":
                st.update(state="failed", exit="1", cleanup="complete" if self.mode == "alongside" else "erased")
            else:
                st.update(state="done", exit="0")
        return st

    def new_lines(self, final=False):
        n = self._available()
        out, self.cursor = self.lines[self.cursor:n], max(self.cursor, n)
        return out

    def result(self):
        return RESULT % self.distro

    def refused(self, nonce):
        return ""

    def alive(self, pid):
        return not self._ended()

    def log_lines(self, count):
        return self.lines[:self.cursor][-count:]


# The made-up situations besides the normal one: name -> (the pages to look at,
# each as (page number, picture name, should Next be enabled: True, False or
# None for no check), how the installation it runs ends: "done", "failed",
# "stopped", or None for none). Main.qml's demoFill(name) fills in the
# answers; scenario_plan() adds what else happens.
SCENARIOS = {
    "nodisk": ([(3, "computer", False), (4, "disk", None)], None),
    "nonus-encrypt": ([(4, "disk", True), (6, "account", True), (8, "summary", True)], None),
    "mok": ([], "done"),
    "fail": ([], "failed"),
    "stop": ([], "stopped"),
    "offline": ([(2, "network", False)], None),
    "slow-probe": ([(2, "network", None), (3, "computer", True)], None),
    "stale": ([(4, "disk", True)], None),
}

# The normal walk: page number, picture name, should Next be enabled.
PAGES = [(0, "01-welcome", True), (1, "02-keyboard", True), (2, "03-network", False),
         (3, "04-computer", True), (4, "05-disk", True), (5, "06-location", True),
         (6, "07-account", True), (7, "08-desktop", True), (8, "09-summary", True)]


def texts(item, out=None):
    """The text of every visible item below this one (a Label's, a TextArea's)."""
    out = [] if out is None else out
    if item is None or not item.isVisible():
        return out
    t = item.property("text")
    if isinstance(t, str):
        out.append(t)
    for child in item.childItems():
        texts(child, out)
    return out


def take_screenshots(app, root, outdir, installer, problems):
    """Walk through the pages and save a picture of each (tests, docs). Next
    must be enabled where the answers are complete: the pages are checked by
    their own `ready`, as a person clicking through would meet it. What goes
    wrong is added to `problems` (the program then exits with an error)."""
    from PyQt6.QtCore import QMetaObject, QTimer, Qt, Q_ARG

    os.makedirs(outdir, exist_ok=True)
    name = scenario()
    prefix = name + "-" if name else ""

    def call(method, *args):
        QMetaObject.invokeMethod(root, method, Qt.ConnectionType.DirectConnection,
                                 *[Q_ARG("QVariant", a) for a in args])

    def save(picture):
        img = root.grabWindow()
        img.save(os.path.join(outdir, prefix + picture + ".png"))

    def current():
        return root.property("currentPage")

    def check_page(picture, want):
        page = current()
        if page is None:
            return
        shown = [t for t in texts(page) if "undefined" in t]
        if shown:
            problems.append("page %s shows 'undefined': %r" % (picture, shown[0][:80]))
        if want is not None:
            ready = bool(page.property("ready"))
            if ready != want:
                problems.append("page %s: Next is %s, expected %s (hint: %r)" % (
                    picture, "enabled" if ready else "disabled", "enabled" if want else "disabled", page.property("hint")))
        if picture in ("07-account", "account"):
            check_asks(page)

    def check_asks(page):
        """The account page's checks are answered by Python (Main.qml's ask()
        and Installer.evaluate): a null from ask() leaves every page looking
        fine, so look for the real answers. (Not a warning: ask() has failed
        quietly before, on a PyQt6 that drops slot results.)"""
        want = backend.password_strength(root.property("password"))
        if not want or page.property("strength") != want:
            problems.append("the account page's password strength is %r, expected %r: "
                            "the answers of Installer.evaluate() do not reach QML" % (page.property("strength"), want))
        mine = root.property("username")
        root.setProperty("username", "root")
        if not page.property("userErr"):
            problems.append("the account page does not refuse the login name 'root': "
                            "the answers of Installer.evaluate() do not reach QML")
        root.setProperty("username", mine)

    def check_end(expect):
        page = current()
        wanted = {"done": "done", "failed": "failed", "stopped": "failed"}[expect]
        if installer.installState != wanted:
            problems.append("the installation ended as %s, expected %s" % (installer.installState, wanted))
            return
        shown = [t for t in texts(page) if "undefined" in t]
        if shown:
            problems.append("the last page shows 'undefined': %r" % shown[0][:80])
        if expect == "done":
            mok = page.property("mok") if page is not None else None
            if mok != "40718263":
                problems.append("the last page does not show the Secure Boot code (it shows %r)" % mok)
        else:
            if not installer.resultCleanup:
                problems.append("the last page does not say what happened to the disk")
            if not installer.resultLogTail:
                problems.append("the last page has no end of the log")
            if expect == "stopped" and "You stopped" not in installer.resultDetails:
                problems.append("the last page does not say that the installation was stopped (%r)" % installer.resultDetails)
            if expect == "stopped" and not installer.resultCleanup.startswith("Nothing is lost"):
                problems.append("the last page does not say that nothing is lost (%r)" % installer.resultCleanup)

    def verify(text, ok):
        if not ok:
            problems.append(text)

    def scenario_plan():
        """The steps of this situation: (kind, ...) tuples, see step()."""
        if not name:
            plan = [("page", i, n, ready) for i, n, ready in PAGES]
            return plan + [("install",), ("wait", 4000), ("shot", "10-installing"), ("end", "done", "11-done")]
        pages, end = SCENARIOS[name]
        plan = [("page", i, n, ready) for i, n, ready in pages]
        if name == "offline":
            plan = [plan[0], ("until", lambda: not installer.wifiBusy, 5000),
                    ("do", lambda: installer.connectWifi("Home Network", "wrong password")), ("wait", 3000),
                    ("do", lambda: (verify("offline: no reason is given for the failed connection", installer.wifiError != ""),
                                    verify("offline: the computer is online", installer.online != 1))),
                    ("page", 2, "network-error", False)]
        elif name == "slow-probe":
            # connected and online long before the slow check of the computer lands
            # (its net=no must not undo it)
            plan = [plan[0], ("until", lambda: not installer.wifiBusy, 5000),
                    ("do", lambda: installer.connectWifi("Home Network", "secret12")), ("wait", 4500),
                    ("do", lambda: verify("slow-probe: not online after connecting", installer.online == 1)),
                    ("until", lambda: not installer.probing, 15000), ("wait", 300),
                    ("do", lambda: verify("slow-probe: the slow check of the computer put the network back to offline",
                                          installer.online == 1)),
                    ("page", 2, "network-online", True), plan[1]]
        elif name == "stale":
            plan = [plan[0], ("do", lambda: verify("stale: the unfinished installation is not listed",
                                                   len(installer.staleDisks) == 1)),
                    ("shot", "disk-stale"), ("do", lambda: installer.cleanupDisk("nda0")),
                    ("until", lambda: not installer.cleanupBusy and not installer.probing, 15000), ("wait", 700),
                    ("do", lambda: (verify("stale: it is still listed after removing it", installer.staleDisks == []),
                                    verify("stale: the removal is not reported",
                                           [r["kind"] for r in installer.cleanupReport] == ["removed", "removed"]))),
                    ("page", 4, "disk-cleaned", True)]
        elif name == "fail":
            plan += [("install",), ("wait", 1500), ("shot", "installing"), ("end", end, "done-failed")]
        elif name == "stop":
            plan += [("install",), ("wait", 1500),
                     ("do", lambda: call("askStop")), ("wait", 600),
                     ("do", lambda: verify("stop: the dialog 'Stop the installation?' did not open", root.property("stopDialogOpen") is True)),
                     ("shot", "stop-dialog"), ("do", lambda: call("confirmStop")), ("wait", 300), ("shot", "stopping"),
                     ("end", end, "done-stopped")]
        elif end:
            plan += [("install",), ("end", end, "done")]
        return plan

    plan = scenario_plan()

    def step():
        if not plan:
            app.quit()
            return
        item = plan.pop(0)
        kind = item[0]
        if kind == "page":
            _, i, picture, want = item
            call("gotoPage", i)
            QTimer.singleShot(700, lambda: (check_page(picture, want), save(picture), step()))
        elif kind == "install":
            call("demoInstall")
            QTimer.singleShot(100, step)
        elif kind == "wait":
            QTimer.singleShot(item[1], step)
        elif kind == "shot":
            save(item[1])
            step()
        elif kind == "do":
            item[1]()
            QTimer.singleShot(50, step)
        elif kind == "until":
            waited = [0]

            def poll():
                waited[0] += 100
                if item[1]() or waited[0] >= item[2]:
                    step()
                else:
                    QTimer.singleShot(100, poll)
            poll()
        elif kind == "end":
            _, expect, picture = item
            waited = [0]

            def poll_end():
                waited[0] += 250
                if installer.installState in ("done", "failed") or waited[0] >= 90000:
                    QTimer.singleShot(700, lambda: (check_end(expect), save(picture), step()))
                else:
                    QTimer.singleShot(250, poll_end)
            poll_end()

    def start():
        call("demoFill", name)
        QTimer.singleShot(500, step)
    QTimer.singleShot(1500, start)
