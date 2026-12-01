#!/usr/bin/env python3
"""Tests for the graphical installer: its logic (luna_installer/backend.py:
reading install.sh --probe, the checks it shares with install.sh, the answers
file (sourced by a real sh here), progress) and, when PyQt6 is installed, the
Qt side (luna_installer/app.py and the QML it serves).

    python3 tests/installer-test.py

The logic runs anywhere with Python 3; the Qt tests are skipped without PyQt6.
"""
import ast
import importlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.path.dirname(HERE)
sys.path.insert(0, INSTALLER)


def find_tree():
    """The LunaBSD tree (install.sh, setup.sh, lib/): LUNABSD_TREE, the tree
    this checkout is the installer/ of, or lunabsd-setup next to it."""
    for d in (os.environ.get("LUNABSD_TREE"), os.path.dirname(INSTALLER),
              os.path.join(os.path.dirname(INSTALLER), "lunabsd-setup")):
        if d and os.path.isfile(os.path.join(d, "install.sh")):
            return d
    sys.exit("installer-test: no LunaBSD tree (set LUNABSD_TREE, or clone lunabsd-setup next to this repository)")


REPO = find_tree()
os.environ["LUNABSD_TREE"] = REPO

from luna_installer import backend, demo  # noqa: E402

QML_DIR = os.path.join(INSTALLER, "qml")
APP_PY = os.path.join(INSTALLER, "luna_installer", "app.py")

try:
    importlib.import_module("PyQt6.QtQml")
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


def qml_text():
    """All the QML, without its // comments (not the // of a URL)."""
    out = []
    for name in sorted(os.listdir(QML_DIR)):
        if name.endswith(".qml"):
            with open(os.path.join(QML_DIR, name), encoding="utf-8") as f:
                out.append(re.sub(r"(?<![:\w])//.*$", "", f.read(), flags=re.M))
    return "\n".join(out)


class Probe(unittest.TestCase):
    def setUp(self):
        self.p = backend.parse_probe(demo.PROBE)

    def test_disks(self):
        names = [d["name"] for d in self.p["disks"]]
        self.assertEqual(names, ["nda0", "da0"])
        nvme = self.p["disks"][0]
        self.assertEqual(nvme["gb"], 1000)
        self.assertEqual(nvme["free_gb"], 238)
        self.assertTrue(nvme["alongside"])
        self.assertTrue(nvme["windows"])
        self.assertEqual(nvme["contents"], "Windows/data (2) EFI")   # trailing space gone
        usb = self.p["disks"][1]
        self.assertTrue(usb["removable"])
        self.assertFalse(usb["alongside"])
        self.assertIn("EFI system partition", usb["why"])

    def test_default_disk_is_never_usb(self):
        # the USB drive is bigger, but the built-in disk is preselected
        self.assertEqual(backend.default_disk(self.p["disks"]), "nda0")
        only_usb = [d for d in self.p["disks"] if d["removable"]]
        self.assertEqual(backend.default_disk(only_usb), "da0")
        self.assertEqual(backend.default_disk([]), "")
        tiny = [dict(self.p["disks"][0], name="vtbd1", gb=0, bytes=376832)]
        self.assertEqual(backend.default_disk(tiny, 30), "")

    def test_report_and_hw(self):
        self.assertEqual(self.p["hw"]["HW_BOOT"], "UEFI")
        self.assertEqual(self.p["hw"]["HW_DESKTOP_WHY"], "")
        statuses = {r["status"] for r in self.p["report"]}
        self.assertEqual(statuses, {"OK", "INFO", "WARN", "NO"})
        self.assertFalse(self.p["net"])
        self.assertEqual(self.p["min_gb"], 30)

    def test_boot_places(self):
        places = backend.boot_places(self.p["boot"]["nda0"], "LunaBSD")
        self.assertTrue(any("firmware boot menu" in x for x in places))
        self.assertTrue(any("Start Windows Boot Manager" in x for x in places))
        locked = backend.boot_places({"limine": "locked"})
        self.assertIn("one command in Linux", locked[0])

    def test_garbage_is_ignored(self):
        p = backend.parse_probe("disk\tonly-two\nhello\n\nreport\tOK\n")
        self.assertEqual(p["disks"], [])
        self.assertEqual(p["report"], [])

    def test_busy_line(self):
        """An installation holds the lock: --probe says only this."""
        p = backend.parse_probe("busy\t4321\tabc123\n")
        self.assertEqual(p["busy"], {"pid": 4321, "run": "abc123"})
        self.assertEqual(p["disks"], [])
        self.assertIsNone(self.p["busy"])                       # (the normal probe: not busy)
        self.assertEqual(backend.parse_probe("busy\n")["busy"], {"pid": 0, "run": ""})

    def test_stale_lines(self):
        gb = 1073741824
        text = demo.PROBE + "".join([
            "stale\tnda0\tnda0p5\t%d\tfbsd-zfs\tunfinished\n" % (98 * gb),
            "stale\tnda0\tnda0p6\t%d\tfbsd-swap\tempty\n" % (8 * gb),
            "stale\tnda0\tnda0p7\t4096\tfbsd-zfs1\tunknown\n",
            "stale\tda0\tda0p2\t%d\tfbsd-zfs\tunknown\n" % gb,
            "stale\tonly\tfour\tfields\n"])
        p = backend.parse_probe(text)
        self.assertEqual(len(p["stale"]), 4)                  # (the short line is ignored)
        self.assertEqual(p["stale"][0], {"disk": "nda0", "part": "nda0p5", "bytes": 98 * gb, "gb": 98,
                                         "label": "fbsd-zfs", "kind": "unfinished"})
        self.assertEqual(self.p["stale"], [])
        per_disk = backend.stale_by_disk(p["stale"], p["disks"])
        self.assertEqual([d["disk"] for d in per_disk], ["nda0", "da0"])
        nda0 = per_disk[0]
        self.assertEqual((nda0["parts"], nda0["unknown"], nda0["gb"]), (["nda0p5", "nda0p6"], ["nda0p7"], 106))
        self.assertEqual(nda0["descr"], "Samsung SSD 980 PRO 1TB")
        self.assertEqual((per_disk[1]["parts"], per_disk[1]["unknown"], per_disk[1]["gb"]), ([], ["da0p2"], 0))
        self.assertEqual(backend.stale_by_disk([]), [])


class Checks(unittest.TestCase):
    """The same rules as install.sh's valid_user, valid_hostname, valid_fullname."""

    def test_username(self):
        ok = ["alex", "a", "_svc", "a-b_c9", "abcdefghijklmnop"]
        bad = ["", "Alex", "9lives", "-x", "a b", "abcdefghijklmnopq", "é", "root", "operator"]
        for n in ok:
            self.assertEqual(backend.check_username(n), "", n)
        for n in bad:
            self.assertNotEqual(backend.check_username(n), "", n)

    def test_system_users_from_passwd(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("root:*:0:0::0:0:Charlie &:/root:/bin/sh\nmessagebus:*:556:556::0:0:D-BUS:/nonexistent:/usr/sbin/nologin\n"
                    "luna:*:1001:1001::0:0:Live user:/home/luna:/bin/sh\nnobody:*:65534:65534::0:0:Unprivileged:/nonexistent:/usr/sbin/nologin\n")
        try:
            reserved = backend.system_users(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(reserved, {"root", "messagebus", "nobody"})
        self.assertNotEqual(backend.check_username("messagebus", reserved), "")
        # the live user's name is free on the installed system
        self.assertEqual(backend.check_username("luna", reserved), "")

    def test_hostname(self):
        for h in ["lunabsd", "alex-laptop", "a", "host.example.org", "A1"]:
            self.assertEqual(backend.check_hostname(h), "", h)
        for h in ["", "-x", "x-", "a b", "x_y", "a" * 65]:
            self.assertNotEqual(backend.check_hostname(h), "", h)

    def test_fullname(self):
        self.assertEqual(backend.check_fullname("Zoë Łukasiewicz-Åström"), "")
        for n in ["", "a:b", 'a"b', "a\\b", "a\nb"]:
            self.assertNotEqual(backend.check_fullname(n), "", repr(n))

    def test_install_sh_fullname_and_disk_contents(self):
        """install.sh's own valid_fullname refuses a newline (grep reads lines),
        and disk_contents does not count free space as a partition."""
        with open(os.path.join(REPO, "install.sh")) as f:
            text = f.read()
        fn = re.search(r"^valid_fullname\(\) \{.*?^\}", text, re.S | re.M).group(0)
        dc = re.search(r"^disk_contents\(\) \{.*?^\}", text, re.S | re.M).group(0)
        script = "NL='\n'\n" + fn + "\n" + dc + "\n" + \
            "gpart() { printf '%s\\n' '=>  40  100  da0  GPT  (1G)' '  40  2  -  free  -  (1K)' " \
            "'  42  50  da0p1  ms-basic-data  (25K)' '  92  48  -  free  -  (24K)'; }\n" + \
            'valid_fullname "$1" && echo ok || echo bad\ndisk_contents da0\n'
        for name, want in (("Alex Morgan", "ok"), ("a\nb", "bad"), ("a:b", "bad")):
            out = subprocess.run(["sh", "-c", script, "sh", name], capture_output=True, check=True).stdout.decode().split("\n")
            self.assertEqual(out[0], want, repr(name))
            self.assertEqual(out[1].strip(), "Windows/data (1)")

    def test_install_sh_swap_gives_way(self):
        """The size the installers offer starts at MIN_GB: install.sh's
        plan_sizes must not then refuse it because automatic swap took part
        of it. A chosen swap size is kept (and refused when it does not fit)."""
        with open(os.path.join(REPO, "install.sh")) as f:
            text = f.read()
        ps = re.search(r"^plan_sizes\(\) \{.*?^\}", text, re.S | re.M).group(0)
        script = ("die() { echo \"DIE: $*\"; exit 0; }\n"
                  "valid_number() { case \"$1\" in ''|*[!0-9]*) return 1 ;; esac; }\n"
                  "disk_secsize() { echo 512; }\nzpool() { return 1; }\n" + ps + "\n"
                  "INSTALL_MODE=alongside MIN_GB=30 FREE_START=2048 POOL=zroot\n"
                  "FREE_GB=$1 FREE_SECTORS=$(( $1 * 1073741824 / 512 )) ZFS_SIZE_GB=$2 HW_RAM_MB=$3 SWAP_SIZE=$4\n"
                  "plan_sizes; echo \"swap=$(( SWAP_SECTORS * 512 / 1048576 )) zfs=$ZFS_GB\"\n")

        def plan(free, asked, ram, swap="auto"):
            return subprocess.run(["sh", "-c", script, "sh", str(free), asked, str(ram), swap],
                                  capture_output=True, check=True).stdout.decode().strip()
        self.assertEqual(plan(30, "30", 16384), "swap=0 zfs=30")
        self.assertEqual(plan(34, "", 16384), "swap=4096 zfs=30")
        self.assertEqual(plan(100, "", 4096), "swap=4096 zfs=96")
        self.assertTrue(plan(30, "30", 16384, "4g").startswith("DIE:"))
        self.assertTrue(plan(29, "", 8192).startswith("DIE:"))

    def test_suggest_username(self):
        self.assertEqual(backend.suggest_username("Alex Morgan"), "alex")
        self.assertEqual(backend.suggest_username("  José  "), "jos")
        self.assertEqual(backend.suggest_username("42 Wallaby"), "u42")
        self.assertEqual(backend.check_username(backend.suggest_username("Alex Morgan")), "")

    def test_passwords(self):
        self.assertNotEqual(backend.check_password("", "", "password"), "")
        self.assertNotEqual(backend.check_password("a", "b", "password"), "")
        self.assertEqual(backend.check_password("x", "x", "password"), "")
        self.assertLess(backend.password_strength("abc"), backend.password_strength("Correct-Horse-9"))
        self.assertTrue(backend.is_ascii_printable("Pass word!"))
        self.assertFalse(backend.is_ascii_printable("pässword"))


    def test_strength_levels(self):
        """The meter's levels for typical passwords (Weak, Weak, Fair, Strong
        are the words; the pages show 0 to 3 bars)."""
        for password, level in (("", 0), ("abc", 0), ("short1A", 1), ("abcdefgh", 1), ("password", 1),
                                ("Password1", 2), ("correct horse battery", 2), ("Tr0ub4dor&3", 2),
                                ("Correct-Horse-9", 3), ("correct horse battery staple 7!", 3)):
            self.assertEqual(backend.password_strength(password), level, password)

    def test_probe_error(self):
        self.assertIn("boom", backend.probe_error(1, "report\tOK\tx\nERROR: boom\n"))
        self.assertIn("no disk driver", backend.probe_error(1, "hw\tHW_BOOT\tUEFI\nno disk driver\n"))
        self.assertIn("error code 2", backend.probe_error(2, "hw\tHW_BOOT\tUEFI\n"))

    def test_live_keyboard(self):
        self.assertEqual(backend.live_keyboard("de"), ("de", "", ""))
        self.assertEqual(backend.live_keyboard("us-intl"), ("us", "intl", ""))
        for xkb in ("ru", "ua", "gr"):
            layout, variant, options = backend.live_keyboard(xkb)
            self.assertEqual(layout, "us," + xkb)      # Latin first: names and passwords can be typed
            self.assertEqual(variant, ",")
            self.assertIn("toggle", options)

    def test_non_latin_layouts_are_listed(self):
        """Every layout of lib/wizard.sh in a script without Latin letters comes
        with US English (add new ones to backend.NON_LATIN_LAYOUTS)."""
        _langs, layouts = backend.read_wizard_tables()
        by_xkb = {l["xkb"]: l["label"] for l in layouts}
        self.assertTrue(backend.NON_LATIN_LAYOUTS <= set(by_xkb), "a listed layout is not in lib/wizard.sh")
        scripts = ("Russian", "Ukrainian", "Greek", "Bulgarian", "Serbian", "Arabic", "Hebrew", "Thai", "Korean",
                   "Georgian", "Armenian", "Persian", "Hindi", "Belarusian", "Macedonian")
        for xkb, label in by_xkb.items():
            if any(w in label for w in scripts):
                self.assertIn(xkb, backend.NON_LATIN_LAYOUTS, label)

    def test_installed_system_gets_the_same_layouts(self):
        """The installed system's KDE (stages/kde.sh) and login screen
        (stages/desktop.sh) add US English to the same layouts as the live
        session: the password chosen here is typed there."""
        for stage in ("stages/kde.sh", "stages/desktop.sh"):
            with open(os.path.join(backend.REPO, stage), encoding="utf-8") as f:
                text = f.read()
            m = re.search(r'^\s*([a-z|]+)\) _xkb="us,\$_xkb" _var="," _opt=grp:alt_shift_toggle ;;', text, re.M)
            self.assertIsNotNone(m, "%s does not put US English first for non-Latin layouts" % stage)
            self.assertEqual(set(m.group(1).split("|")), backend.NON_LATIN_LAYOUTS, stage)


def source_answers(text):
    """Source the answers file with a real sh, return the variables."""
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".conf") as f:
        f.write(text)
    try:
        script = '. "$1"; for k in %s; do eval "printf \'%%s\\0%%s\\0\' $k \\"\\$$k\\""; done' % " ".join(backend.ANSWER_KEYS)
        out = subprocess.run(["sh", "-c", script, "sh", f.name], capture_output=True, check=True).stdout.decode()
    finally:
        os.unlink(f.name)
    parts = out.split("\0")[:-1]
    return dict(zip(parts[0::2], parts[1::2]))


class Answers(unittest.TestCase):
    BASE = {
        "disk": "nda0", "mode": "alongside", "size_gb": 180, "fullname": "Alex Morgan",
        "username": "alex", "hostname": "alex-laptop", "password": "secret",
        "timezone": "Europe/Berlin", "language": "de", "layout": "de", "desktop": "kde",
        "terminal": "fish", "input_methods": [],
    }

    def test_roundtrip_through_sh(self):
        tricky = "it's \"$HOME\" `id` \\ $(reboot) ; & | * ?"
        a = dict(self.BASE, password=tricky, fullname="O'Brien Émile", encrypt=True, passphrase="p a$s")
        v = source_answers(backend.build_answers(a))
        self.assertEqual(v["USER_PASSWORD"], tricky)
        self.assertEqual(v["ROOT_PASSWORD"], tricky)          # same as the user's
        self.assertEqual(v["USER_FULLNAME"], "O'Brien Émile")
        self.assertEqual(v["ENCRYPT"], "yes")
        self.assertEqual(v["ENCRYPT_PASSPHRASE"], "p a$s")
        self.assertEqual(v["ZFS_SIZE_GB"], "180")
        self.assertEqual(v["INSTALL_MODE"], "alongside")
        self.assertEqual(v["BOOT_DEFAULT"], "keep")
        self.assertEqual(v["WIZ_LANG"], "de")
        self.assertEqual(v["INPUT_METHODS"], "none")
        self.assertEqual(v["RTC_LOCAL"], "auto")
        self.assertEqual(v["PKG_BRANCH"], "latest")       # the default: newest packages

    def test_erase_has_no_size_and_separate_root(self):
        a = dict(self.BASE, mode="erase", root_password="admin", boot_first=True,
                 input_methods=["vi", "bogus", "ja"], apps=False, gaming=True)
        v = source_answers(backend.build_answers(a))
        self.assertEqual(v["ZFS_SIZE_GB"], "")
        self.assertEqual(v["ROOT_PASSWORD"], "admin")
        self.assertEqual(v["BOOT_DEFAULT"], "freebsd")
        self.assertEqual(v["INPUT_METHODS"], "vi ja")
        self.assertEqual(v["INSTALL_APPS"], "no")
        self.assertEqual(v["INSTALL_GAMING"], "yes")
        self.assertEqual(v["ENCRYPT"], "no")
        self.assertEqual(v["ENCRYPT_PASSPHRASE"], "")

    def test_package_branch(self):
        v = source_answers(backend.build_answers(dict(self.BASE, pkg_branch="quarterly")))
        self.assertEqual(v["PKG_BRANCH"], "quarterly")
        # Hyprland needs latest whatever was chosen
        v = source_answers(backend.build_answers(dict(self.BASE, pkg_branch="quarterly", desktop="both")))
        self.assertEqual(v["PKG_BRANCH"], "latest")
        with self.assertRaises(ValueError):
            backend.build_answers(dict(self.BASE, pkg_branch="weekly"))

    def test_refuses_what_install_sh_refuses(self):
        for change in ({"disk": ""}, {"mode": ""}, {"username": "Root"}, {"hostname": "a b"},
                       {"password": ""}, {"encrypt": True, "passphrase": ""}, {"desktop": "gnome"},
                       {"fullname": "a:b"}):
            with self.assertRaises(ValueError, msg=str(change)):
                backend.build_answers(dict(self.BASE, **change))

    def test_none_means_not_answered(self):
        """QML's undefined arrives as None (a list that was never set, a
        switch never touched): the same as leaving it out."""
        a = dict(self.BASE, input_methods=None, apps=None, printing=None, gaming=None, dev=None, firewall=None,
                 snapshots=None, encrypt=None, passphrase=None, boot_first=None, root_password=None,
                 timezone=None, layout=None, language=None, desktop=None, terminal=None, pkg_branch=None)
        v = source_answers(backend.build_answers(a))
        self.assertEqual(v["INPUT_METHODS"], "none")
        self.assertEqual(v["INSTALL_APPS"], "yes")          # the defaults
        self.assertEqual(v["INSTALL_GAMING"], "no")
        self.assertEqual(v["ENCRYPT"], "no")
        self.assertEqual(v["TIMEZONE"], "UTC")
        self.assertEqual(v["DESKTOP"], "kde")
        self.assertEqual(v["ROOT_PASSWORD"], "secret")
        # but what has to be there stays required
        for key in ("disk", "mode", "username", "password"):
            with self.assertRaises(ValueError, msg=key):
                backend.build_answers(dict(self.BASE, **{key: None}))

    def test_passphrase_must_be_ascii(self):
        """The passphrase is typed before the keyboard layout is loaded."""
        for bad in ("pässwort", "пароль", "pass\tword", "日本語"):
            with self.assertRaises(ValueError, msg=bad) as cm:
                backend.build_answers(dict(self.BASE, encrypt=True, passphrase=bad))
            self.assertIn("passphrase", str(cm.exception))
        # a login password with accents is fine when the disk is not encrypted
        v = source_answers(backend.build_answers(dict(self.BASE, password="pässwort", passphrase="pässwort")))
        self.assertEqual(v["ENCRYPT_PASSPHRASE"], "")
        v = source_answers(backend.build_answers(dict(self.BASE, encrypt=True, passphrase="Correct-Horse 9!")))
        self.assertEqual(v["ENCRYPT_PASSPHRASE"], "Correct-Horse 9!")

    def test_size_is_checked_against_the_disk(self):
        disk = dict(self.BASE, min_gb=30, free_gb=238)
        for size, ok in ((30, True), (238, True), (180, True), (29, False), (239, False), (0, True), (-5, False)):
            if ok:
                v = source_answers(backend.build_answers(dict(disk, size_gb=size)))
                self.assertEqual(v["ZFS_SIZE_GB"], str(size) if size else "")
            else:
                with self.assertRaises(ValueError, msg=str(size)):
                    backend.build_answers(dict(disk, size_gb=size))
        for bad in ("lots", "1e999", "nan", [1]):
            with self.assertRaises(ValueError, msg=str(bad)) as cm:
                backend.build_answers(dict(disk, size_gb=bad))
            self.assertIn("not a number", str(cm.exception))
        # numbers from QML are floats, from a file strings
        self.assertEqual(source_answers(backend.build_answers(dict(disk, size_gb=180.0)))["ZFS_SIZE_GB"], "180")
        self.assertEqual(source_answers(backend.build_answers(dict(disk, size_gb="180")))["ZFS_SIZE_GB"], "180")
        # without the disk's numbers, install.sh checks; erasing has no size
        self.assertEqual(source_answers(backend.build_answers(dict(self.BASE, size_gb=5)))["ZFS_SIZE_GB"], "5")
        v = source_answers(backend.build_answers(dict(disk, mode="erase", size_gb=999)))
        self.assertEqual(v["ZFS_SIZE_GB"], "")
        # the two numbers are for checking only
        self.assertNotIn("free_gb", backend.build_answers(disk).lower())
        self.assertNotIn("min_gb", backend.build_answers(disk).lower())

    def test_every_key_is_written(self):
        text = backend.build_answers(self.BASE)
        for k in backend.ANSWER_KEYS:
            self.assertIn("\n%s=" % k, text)

    def test_secure_boot_answer(self):
        self.assertEqual(source_answers(backend.build_answers(self.BASE))["SECURE_BOOT"], "auto")
        self.assertEqual(source_answers(backend.build_answers(dict(self.BASE, secure_boot="off")))["SECURE_BOOT"], "off")
        with self.assertRaises(ValueError):
            backend.build_answers(dict(self.BASE, secure_boot="maybe"))
        # install.sh accepts exactly these (sb_decide)
        with open(os.path.join(REPO, "install.sh")) as f:
            body = f.read()
        self.assertIn('case "$SECURE_BOOT" in\n\tauto) ;;\n\toff)', body)


class SecureBootTest(unittest.TestCase):
    def test_probe_line(self):
        p = backend.parse_probe("secureboot\ton\tshim\t\n")
        self.assertEqual(p["secureboot"], {"state": "on", "plan": "shim", "why": ""})
        p = backend.parse_probe("secureboot\ton\tnone\tthis installer cannot sign the boot loader\n")
        self.assertEqual(p["secureboot"]["why"], "this installer cannot sign the boot loader")
        self.assertEqual(backend.parse_probe("")["secureboot"]["plan"], "none")

    def test_install_sh_prints_it(self):
        with open(os.path.join(REPO, "install.sh")) as f:
            body = f.read()
        self.assertIn("printf 'secureboot\\t%s\\t%s\\t%s\\n' \"$SB_STATE\" \"$SB_PLAN\"", body)

    def test_words(self):
        s = backend.secureboot_summary
        self.assertEqual(s({"state": "on", "plan": "shim"})["status"], "OK")
        self.assertIn("code", s({"state": "on", "plan": "shim"})["text"])
        self.assertIn("Setup Mode", s({"state": "setup", "plan": "own"})["short"])
        self.assertEqual(s({"state": "on", "plan": "none", "why": "x"})["status"], "NO")
        self.assertIn("secureboot enable", s({"state": "off", "plan": "none"})["text"])
        self.assertEqual(s({"state": "unsupported", "plan": "none"})["status"], "")

    def test_code_from_install_sh_message(self):
        text = demo.RESULT % backend.read_distro()
        self.assertEqual(backend.mok_code(backend.result_details(text, "LunaBSD")), "40718263")
        rest = backend.drop_mok(backend.result_details(text, "LunaBSD"))
        self.assertNotIn("40718263", rest)
        self.assertIn("firmware boot menu", rest)
        self.assertEqual(backend.mok_code("nothing here"), "")
        # the demo text is what install.sh writes
        with open(os.path.join(REPO, "install.sh")) as f:
            body = f.read()
        self.assertIn("Enroll MOK, then Continue, then Yes, type this code and press Enter:", body)


class ProgressTest(unittest.TestCase):
    def test_monotonic_and_complete(self):
        p = backend.Progress()
        last = 0.0
        titles = set()
        for line in demo.install_lines():
            p.feed(line)
            self.assertGreaterEqual(p.fraction, last, line)
            last = p.fraction
            titles.add(p.title)
        self.assertGreater(p.fraction, 0.97)
        self.assertIn("Installing KDE Plasma (the longest part)", titles)
        self.assertIn("Downloading and installing the base system", titles)

    def test_install_sh_lines(self):
        p = backend.Progress()
        p.feed("\n==== Installing the desktop (the long part) ====")
        start = p.fraction
        p.feed("==== kde ====")
        k = p.fraction
        p.feed("       [100/400] Fetching plasma6-kwin-6.8.3.pkg: .......... done")
        mid = p.fraction
        p.feed("       [400/400] Installing qt6-base-6.11.3...")
        self.assertLess(start, k)
        self.assertLess(k, mid)
        self.assertLess(mid, p.fraction)
        self.assertEqual(p.detail, "Installing qt6-base-6.11.3")
        p.feed("WARNING: something odd")      # unknown lines change nothing
        self.assertEqual(p.title, "Installing KDE Plasma (the longest part)")

    def test_steps_in_install_sh_order(self):
        """INSTALL_STEPS' shares follow the order in which install.sh runs its
        parts (the do_* calls at its end), not the order they are written in:
        do_boot runs after the desktop (do_setup)."""
        with open(os.path.join(backend.REPO, "install.sh")) as f:
            text = f.read()
        bodies = dict(re.findall(r"(?ms)^(do_[a-z]+)\(\) \{\n(.*?)^\}", text))
        calls = [l for l in text.splitlines() if re.fullmatch(r"do_[a-z]+", l) and l in bodies]
        self.assertIn("do_boot", calls)
        shares = []
        for fn in calls:
            for title in re.findall(r'^\s*step "([^"$]+)', bodies[fn], re.M):
                match = [frac for key, frac, _ in backend.INSTALL_STEPS if title.startswith(key)]
                self.assertTrue(match, "install.sh's step %r (in %s) has no INSTALL_STEPS entry" % (title, fn))
                shares.append((match[0], fn, title))
        self.assertEqual(shares, sorted(shares, key=lambda s: s[0]),
                         "INSTALL_STEPS is not in install.sh's order: %r" % shares)
        boot = next(s[0] for s in shares if s[1] == "do_boot")
        self.assertGreaterEqual(boot, backend.DESKTOP_END)

    def test_stage_names_match_setup_sh(self):
        with open(os.path.join(backend.REPO, "setup.sh")) as f:
            line = next(l for l in f if l.startswith("STAGES="))
        stages = line.split('"')[1].split()
        self.assertEqual([s for s, _ in backend.STAGES], stages)


class Tables(unittest.TestCase):
    def test_wizard_tables(self):
        langs, layouts = backend.read_wizard_tables()
        self.assertIn("vi", [l["code"] for l in langs])
        self.assertIn("de", [l["xkb"] for l in layouts])
        for lang, lay in backend.LANG_LAYOUTS.items():
            self.assertIn(lay, [l["xkb"] for l in layouts], lang)
        for lang in backend.LANG_ZONES:
            self.assertIn(lang, [l["code"] for l in langs])

    def test_distro(self):
        d = backend.read_distro()
        self.assertEqual(d["DISTRO_NAME"], "LunaBSD")
        self.assertTrue(d["FREEBSD_RELEASE"].startswith("15."))

    def test_result_details(self):
        text = demo.RESULT % backend.read_distro()
        out = backend.result_details(text, "LunaBSD")
        self.assertFalse(out.startswith("LunaBSD is installed"))
        self.assertIn("firmware boot menu", out)
        self.assertEqual(backend.result_details("LunaBSD is installed.\n\nRemove the USB stick and restart the computer.", "LunaBSD"), "")


class RunProtocol(unittest.TestCase):
    """What the installer reads from install.sh's run (the state directory, --status,
    --cleanup) and how it starts it: lunabsd-setup's side is written to the same
    protocol (see CLAUDE.md here)."""

    def test_status_file(self):
        st = backend.parse_status("run=ab12\npid=345\nstate=running\nmode=alongside\ndisk=nda0\n"
                                  "left=nda0p5 nda0p6\nnot a line\n=x\nBAD KEY=1\n")
        self.assertEqual(st, {"run": "ab12", "pid": "345", "state": "running", "mode": "alongside",
                              "disk": "nda0", "left": "nda0p5 nda0p6"})
        self.assertEqual(backend.status_pid(st), 345)
        self.assertEqual(backend.status_pid({}), 0)
        self.assertEqual(backend.parse_status(""), {})

    def test_state_dir_follows_the_environment_when_used(self):
        old = os.environ.pop("FBS_STATE_DIR", None)
        try:
            self.assertEqual(backend.state_dir(), "/var/run/luna-install")   # install.sh's default too (doas may hand it a clean environment)
            os.environ["FBS_STATE_DIR"] = "/somewhere"
            self.assertEqual(backend.state_dir(), "/somewhere")
        finally:
            os.environ.pop("FBS_STATE_DIR", None)
            if old is not None:
                os.environ["FBS_STATE_DIR"] = old

    def test_pid_alive(self):
        self.assertTrue(backend.pid_alive(os.getpid()))
        dead = subprocess.Popen(["sh", "-c", "exit 0"])
        dead.wait()
        self.assertFalse(backend.pid_alive(dead.pid))
        self.assertTrue(backend.pid_alive(0))           # not known: nothing is said
        self.assertTrue(backend.pid_alive(1))           # init: alive, whoever we are (EPERM counts as alive)
        self.assertFalse(backend.pid_alive(10 ** 40))   # no process has this number (a damaged status file must not raise)

    def test_out_follower_splits_on_newlines_only(self):
        """The chunk-split bug: a read that ends in the middle of a line or of a
        character must not tear it."""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out")
            f = backend.OutFollower(path)
            self.assertEqual(f.read(), [])                 # (not there yet)
            data = "==== Partitioning ====\n  -> mal\u00e9\nsecond line\r\nprogress 10%\rprogress 50%\nlast".encode("utf-8")
            cut = data.index("\u00e9".encode("utf-8")) + 1         # in the middle of the two bytes of the e
            with open(path, "wb") as w:
                w.write(data[:cut])
            self.assertEqual(f.read(), ["==== Partitioning ===="])
            with open(path, "ab") as w:
                w.write(data[cut:])
            self.assertEqual(f.read(), ["  -> mal\u00e9", "second line", "progress 50%"])   # (\r: the last state of the line)
            self.assertEqual(f.read(), [])
            self.assertEqual(f.read(final=True), ["last"])    # the unfinished last line, when the run ended
            self.assertEqual(f.read(final=True), [])
            with open(path, "w") as w:                       # replaced by a newer run: from the start
                w.write("new run\n")
            self.assertEqual(f.read(), ["new run"])

    def test_run_dir(self):
        with tempfile.TemporaryDirectory() as d:
            run = backend.RunDir(d, os.path.join(d, "log"))
            self.assertEqual((run.status(), run.new_lines(), run.result(), run.refused("n1"), run.log_lines(5)), ({}, [], "", "", []))
            for name, text in (("status", "run=r1\nstate=done\n"), ("out", "a\nb\n"), ("result", "Done.\n\n"),
                               ("refused.n1", "Another installation is running (pid 7).\nmore\n"),
                               ("log", "1\n2\n3\n")):
                with open(os.path.join(d, name), "w") as w:
                    w.write(text)
            self.assertEqual(run.status(), {"run": "r1", "state": "done"})
            self.assertEqual(run.new_lines(), ["a", "b"])
            self.assertEqual(run.result(), "Done.")
            self.assertEqual(run.refused("n1"), "Another installation is running (pid 7).")
            self.assertEqual(run.log_lines(2), ["2", "3"])
            self.assertEqual(run.log_lines(0 + 99), ["1", "2", "3"])

    def test_status_line_of_install_sh(self):
        p = backend.parse_run_state
        self.assertEqual(p("idle\n"), {"kind": "idle"})
        self.assertEqual(p("busy\t4321\tabc\n"), {"kind": "busy", "pid": 4321, "run": "abc"})
        self.assertEqual(p("ended\tabc\tfailed\t1\n"), {"kind": "ended", "run": "abc", "state": "failed", "exit": 1})
        self.assertEqual(p("crashed\tabc\n"), {"kind": "crashed", "run": "abc"})
        # an install.sh that does not know --status says so on stderr: idle
        self.assertEqual(p("install.sh: unknown option --status\n"), {"kind": "idle"})
        self.assertEqual(p(""), {"kind": "idle"})

    def test_start_command(self):
        """The command that starts the installation, exactly (lunabsd-setup's
        install.sh is written for it)."""
        run = ["/usr/bin/env", "NO_COLOR=1", "/bin/sh", "/t/install.sh", "--config", "/tmp/x/answers.conf", "--yes",
               "--consume-config", "--run-id", "n0nce"]
        self.assertEqual(backend.launch_command("/t/install.sh", "/tmp/x/answers.conf", "n0nce"),
                         ["doas", "/usr/sbin/daemon", "-f"] + run)
        self.assertEqual(backend.launch_command("/t/install.sh", "/tmp/x/answers.conf", "n0nce", prefix=()),
                         ["/usr/sbin/daemon", "-f"] + run)
        # the test hook replaces only what starts it in the background; install.sh's own argument list is the same
        hooked = backend.launch_command("/t/install.sh", "/tmp/x/answers.conf", "n0nce", prefix=(), daemon=False)
        self.assertEqual(hooked[-len(run):], run)
        self.assertEqual(hooked[:3], ["/bin/sh", "-c", '"$@" </dev/null >/dev/null 2>&1 &'])

    def test_cleanup_lines(self):
        r = backend.parse_cleanup("removed\tnda0p5\t106000000000\nkept\tnda0p6\tin use as swap\nnoise\nkept\tnda0p7\n")
        self.assertEqual([x["kind"] for x in r], ["removed", "kept", "kept"])
        self.assertEqual(r[0]["text"], "Removed nda0p5 (99 GB).")
        self.assertEqual(r[1]["text"], "Kept nda0p6: in use as swap.")
        self.assertIn("not an unfinished installation", r[2]["text"])
        self.assertEqual(backend.parse_cleanup(""), [])

    def test_wording_after_a_run_that_did_not_finish(self):
        w = backend.cleanup_wording
        self.assertEqual(w("complete"), "Nothing is lost: the partitions the installer had made were removed.")
        self.assertIn("nda0p5, nda0p6", w("partial", "alongside", "nda0p5 nda0p6"))
        self.assertIn("could not be removed", w("partial"))
        self.assertEqual(w("erased"), "The disk was erased, as you chose; install again to use it.")
        self.assertEqual(w("none"), "Nothing was changed on the disk.")
        # not known (killed): nothing is claimed
        self.assertNotIn("Nothing is lost", w("", "alongside"))
        self.assertIn("may already have been erased", w("", "erase"))
        self.assertIn("The partitions it made are removed; your other systems are not touched.", backend.stop_wording("alongside"))
        self.assertIn("The disk stays erased; you would have to install again to use it.", backend.stop_wording("erase"))
        self.assertTrue(backend.stop_wording(""))

    def test_cause(self):
        c = backend.end_cause
        self.assertEqual(c("stopped", 143, []), "You stopped the installation.")
        self.assertEqual(c("failed", 1, ["==== x ====", "ERROR: no space left", "tail"]),
                         "The installation stopped with an error: no space left")
        self.assertIn("(exit code 1) without saying why", c("failed", 1, []))
        self.assertIn("(exit code 2).", c("failed", 2, ["something"]))
        self.assertIn("no longer running", c("crashed", None, []))
        self.assertIn("did not start", c("notstarted", None, []))
        for state in ("stopped", "failed", "crashed", "notstarted"):
            self.assertNotIn("undefined", c(state, None, []))
        self.assertEqual(backend.last_error(["ERROR first", "ok", "FATAL: second"]), "second")
        self.assertEqual(backend.last_error(["no error here"]), "")

    def test_tail_lines(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "log")
            with open(path, "w") as w:
                w.write("".join("line %d\n" % i for i in range(1, 101)))
            self.assertEqual(backend.tail_lines(path, 3), ["line 98", "line 99", "line 100"])
            self.assertEqual(len(backend.tail_lines(path, 0)), 100)
            self.assertEqual(backend.tail_lines(path + "x", 5), [])
            small = backend.tail_lines(path, 500, max_bytes=40)            # (the cut first line is dropped)
            self.assertEqual(small[-1], "line 100")
            self.assertTrue(all(l.startswith("line ") and l.split()[1].isdigit() for l in small))


class DemoRunTest(unittest.TestCase):
    """The made-up run has the interface of backend.RunDir (one way of following serves both)."""

    class Clock:
        now = 0.0

        def __call__(self):
            return self.now

    def run_at(self, outcome="done", mode="alongside"):
        clock = self.Clock()
        saved = demo.TICK_MS
        demo.TICK_MS = 10
        try:
            run = demo.DemoRun("n1", mode, {"DISTRO_NAME": "LunaBSD"}, outcome, clock)
        finally:
            demo.TICK_MS = saved
        return run, clock

    def test_runs_to_the_end(self):
        run, clock = self.run_at()
        self.assertEqual(run.status()["state"], "running")
        self.assertEqual(run.status()["run"], "n1")
        self.assertTrue(run.alive(1))
        clock.now = 0.05
        self.assertEqual(len(run.new_lines()), 5)               # 10 ms a line
        self.assertEqual(run.new_lines(), [])
        clock.now = 1000
        self.assertEqual(run.status()["state"], "done")
        self.assertEqual(run.status()["exit"], "0")
        self.assertFalse(run.alive(1))
        self.assertGreater(len(run.new_lines(final=True)), 100)
        self.assertIn("40718263", run.result())
        self.assertEqual(run.refused("n1"), "")

    def test_failure_and_stop(self):
        run, clock = self.run_at("failed")
        clock.now = 1000
        st = run.status()
        self.assertEqual((st["state"], st["exit"], st["cleanup"]), ("failed", "1", "complete"))
        self.assertTrue(run.new_lines()[-1].startswith("ERROR:"))
        self.assertTrue(run.log_lines(5)[-1].startswith("ERROR:"))
        erase, clock = self.run_at("failed", "erase")
        clock.now = 1000
        self.assertEqual(erase.status()["cleanup"], "erased")
        run, clock = self.run_at()
        clock.now = 0.5
        run.new_lines()
        run.stop()
        self.assertEqual(run.status()["state"], "stopping")
        self.assertTrue(run.alive(1))
        clock.now += demo.STOP_MS / 1000 + 0.1
        st = run.status()
        self.assertEqual((st["state"], st["cleanup"]), ("stopped", "complete"))
        rest = run.new_lines()
        self.assertEqual(rest[0], "Stopping the installation")
        self.assertIn("  removed the unfinished partition nda0p5", rest)
        self.assertFalse(run.alive(1))


class DemoTest(unittest.TestCase):
    def test_scenarios(self):
        old = os.environ.get("LUNA_DEMO")
        try:
            os.environ["LUNA_DEMO"] = "nodisk"
            p = backend.parse_probe(demo.probe_text())
            self.assertEqual((p["disks"], p["boot"]), ([], {}))
            self.assertTrue(p["report"])          # the rest of the computer is still there
            os.environ["LUNA_DEMO"] = ""
            self.assertEqual(demo.probe_text(), demo.PROBE)
        finally:
            if old is None:
                os.environ.pop("LUNA_DEMO", None)
            else:
                os.environ["LUNA_DEMO"] = old
        for name, (pages, end) in demo.SCENARIOS.items():
            self.assertTrue(name and isinstance(pages, list))
            self.assertIn(end, ("done", "failed", "stopped", None), name)
        self.assertEqual(demo.run_outcome(), "done")

    def test_situations_of_the_demo(self):
        """stale: the probe lists what an unfinished installation left, until it is removed."""
        old = os.environ.get("LUNA_DEMO")
        demo.STATE.pop("cleaned", None)
        try:
            os.environ["LUNA_DEMO"] = "stale"
            p = backend.parse_probe(demo.probe_text())
            self.assertEqual([x["kind"] for x in p["stale"]], ["unfinished", "empty"])
            self.assertEqual(backend.stale_by_disk(p["stale"], p["disks"])[0]["gb"], 106)
            self.assertEqual([x["kind"] for x in backend.parse_cleanup(demo.cleanup_text())], ["removed", "removed"])
            self.assertEqual(backend.parse_probe(demo.probe_text())["stale"], [])
            os.environ["LUNA_DEMO"] = "fail"
            self.assertEqual(demo.run_outcome(), "failed")
            os.environ["LUNA_DEMO"] = "offline"
            self.assertFalse(demo.connect_ok())
            os.environ["LUNA_DEMO"] = "slow-probe"
            self.assertGreater(demo.probe_ms(), 3000)
        finally:
            demo.STATE.pop("cleaned", None)
            if old is None:
                os.environ.pop("LUNA_DEMO", None)
            else:
                os.environ["LUNA_DEMO"] = old


_QT_APP = []


def qt_app():
    """The one QGuiApplication of this process (off screen)."""
    if not _QT_APP:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtGui import QGuiApplication
        _QT_APP.append(QGuiApplication.instance() or QGuiApplication(sys.argv[:1]))
    return _QT_APP[0]


def spin(until, seconds=10):
    """Run Qt's event loop until until() or the time is up."""
    from PyQt6.QtCore import QCoreApplication
    end = time.time() + seconds
    while not until() and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    return until()


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class InstallerSource(unittest.TestCase):
    """What the Installer class offers QML (checked in its source and through
    Qt's meta object). PyQt6 6.11.0 with Qt 6.11.2 or newer registers every
    pyqtSlot(result=...) as returning void, so QML gets undefined from it:
    Installer has none; questions go through evaluate() and answers through
    properties and signals."""

    @classmethod
    def setUpClass(cls):
        qt_app()
        from luna_installer import app
        cls.app = app
        with open(APP_PY, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        cls.cls_node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Installer")

    def slot_functions(self):
        for node in self.cls_node.body:
            if isinstance(node, ast.FunctionDef):
                slots = [d for d in node.decorator_list
                         if isinstance(d, ast.Call) and getattr(d.func, "id", "") == "pyqtSlot"]
                if slots:
                    yield node, slots[0]

    def test_no_slot_has_a_result(self):
        slots = list(self.slot_functions())
        self.assertGreater(len(slots), 5)
        for node, deco in slots:
            self.assertEqual([k.arg for k in deco.keywords if k.arg == "result"], [], node.name)

    def test_every_slot_is_guarded(self):
        """An error in a slot must show a notice, not end the program."""
        for node, _deco in self.slot_functions():
            names = [getattr(d, "id", "") for d in node.decorator_list]
            self.assertIn("guarded", names, node.name)

    def test_meta_object_slots_are_void(self):
        from PyQt6.QtCore import QMetaMethod, QMetaType
        mo = self.app.Installer.staticMetaObject
        slots = [mo.method(i) for i in range(mo.methodOffset(), mo.methodCount())
                 if mo.method(i).methodType() == QMetaMethod.MethodType.Slot]
        self.assertGreater(len(slots), 5)
        for m in slots:
            self.assertEqual(m.returnType(), QMetaType.Type.Void.value, str(m.name()))

    def test_startup_check(self):
        """The check is true on a PyQt6/Qt pair that works, and main() says so
        on stderr, in one line, only when slot results are void."""
        import io
        from unittest import mock
        self.assertIsInstance(self.app.slot_results_work(), bool)
        for works, lines in ((True, 0), (False, 1)):
            err = io.StringIO()
            with mock.patch.object(self.app, "slot_results_work", lambda works=works: works), \
                    mock.patch.object(sys, "stderr", err):
                self.app.report_void_slot_results()
            self.assertEqual(len(err.getvalue().splitlines()), lines)
            if lines:
                self.assertIn("registers slot results as void (worked around)", err.getvalue())
                self.assertIn("PyQt6 ", err.getvalue())

    def members(self):
        mo = self.app.Installer.staticMetaObject
        def text(v):        # (a str or a QByteArray, depending on the PyQt6 version)
            return v if isinstance(v, str) else bytes(v).decode()
        props = {text(mo.property(i).name()) for i in range(mo.propertyCount())}
        methods = {}
        for i in range(mo.methodCount()):
            m = mo.method(i)
            methods[text(m.name())] = m.methodType()
        return props, methods

    def test_qml_uses_only_what_exists(self):
        """Every installer.X in the QML is a property, a signal or a slot (and a
        call is a slot, a plain use a property)."""
        from PyQt6.QtCore import QMetaMethod
        props, methods = self.members()
        text = qml_text()
        calls = set(re.findall(r"(?<![\w.])installer\.(\w+)\(", text))
        plain = set(re.findall(r"(?<![\w.])installer\.(\w+)(?!\w|\()", text))
        self.assertGreater(len(calls | plain), 20)
        for name in sorted(calls):
            self.assertEqual(methods.get(name), QMetaMethod.MethodType.Slot, "installer.%s() is not a slot" % name)
        for name in sorted(plain):
            self.assertTrue(name in props or methods.get(name) == QMetaMethod.MethodType.Signal,
                            "installer.%s is not a property or a signal" % name)

    def test_evaluate_whitelist_matches_the_qml(self):
        """What QML asks (app.ask("name", ...)) is what evaluate() answers. The
        last page gets mokCode and withoutMok from Python as properties when the
        installation ends, so QML does not ask for those two."""
        text = qml_text()
        asked = set(re.findall(r'(?<![\w])app\.ask\(\s*"(\w+)"', text))
        self.assertEqual(len(re.findall(r"(?<![\w])app\.ask\(", text)),
                         len(re.findall(r'(?<![\w])app\.ask\(\s*"\w+"', text)), "ask() needs a literal name")
        self.assertEqual(re.findall(r'(?<![\w.])ask\(\s*"', text), [], "write app.ask(...)")
        whitelist = set(self.app.Installer("install", True)._checks)
        self.assertLessEqual(asked, whitelist)
        self.assertEqual(whitelist - asked, {"mokCode", "withoutMok"})

    def test_no_page_calls_a_slot_for_its_text(self):
        """DonePage works from the properties set when the installation ends."""
        with open(os.path.join(QML_DIR, "DonePage.qml"), encoding="utf-8") as f:
            done = f.read()
        for name in ("mokCode", "withoutMok", "logPath"):
            self.assertNotIn(name, done)


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class InstallerBehaviour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()
        from luna_installer import app
        cls.app = app

    def installer(self):
        inst = self.app.Installer("install", True)
        inst.notices = []
        inst.notice.connect(inst.notices.append)
        return inst

    GOOD = {"disk": "nda0", "mode": "alongside", "size_gb": 180, "free_gb": 238, "min_gb": 30,
            "fullname": "Alex Morgan", "username": "alex", "hostname": "alex-pc", "password": "secret"}

    def test_probe_properties(self):
        inst = self.installer()
        self.assertEqual(inst.secureBootInfo["status"], "")        # before the probe: nothing to say
        inst._probeDone(0, demo.PROBE)
        self.assertEqual(inst.secureBootInfo["status"], "OK")
        self.assertIn("code", inst.secureBootInfo["text"])
        self.assertEqual(inst.defaultDiskName, "nda0")
        self.assertTrue(any("firmware boot menu" in x for x in inst.bootPlacesByDisk["nda0"]))
        self.assertEqual(inst.probeError, "")
        self.assertEqual(inst.langZones["vi"], "Asia/Ho_Chi_Minh")
        self.assertEqual(inst.langLayouts["de"], "de")
        self.assertEqual(inst.langIms["ja"], "ja")
        self.assertEqual(inst.logFile, "/tmp/freebsd-install.log")
        self.assertEqual(inst.nonLatinLayouts, ["gr", "ru", "ua"])

    def test_probe_that_failed_is_an_error_even_with_data(self):
        inst = self.installer()
        inst._probeDone(1, demo.PROBE + "ERROR: no disk driver\n")
        self.assertIn("no disk driver", inst.probeError)
        inst2 = self.installer()
        inst2._probeDone(0, "")
        self.assertEqual((inst2.probeError, inst2.probe["disks"], inst2.defaultDiskName), ("", [], ""))

    def test_evaluate_without_qml(self):
        """evaluate() on a plain object stands in for a JS object."""
        qt_app()
        from PyQt6.QtQml import QJSValue, QJSEngine
        inst = self.installer()
        engine = QJSEngine()

        def ask(name, *args):
            out = engine.newObject()
            inst.evaluate(name, list(args), out)
            j = out.property("json")
            return None if j.isUndefined() else json.loads(j.toString())
        self.assertIn("system uses", ask("checkUsername", "root"))
        self.assertEqual(ask("checkUsername", "alex"), "")
        self.assertEqual(ask("strength", "Correct-Horse-9"), 3)
        self.assertIs(ask("isAscii", "abc"), True)
        self.assertIs(ask("isAscii", "pässword"), False)
        self.assertEqual(ask("suggestUsername", "Alex Morgan"), "alex")
        self.assertEqual(ask("mokCode", demo.RESULT % inst.distro), "40718263")
        self.assertIsNone(ask("noSuchCheck", "x"))
        old_stderr, sys.stderr = sys.stderr, open(os.devnull, "w")       # (it reports the mistake there)
        try:
            self.assertIsNone(ask("checkPassword", "only one argument"))     # null, no crash
        finally:
            sys.stderr.close()
            sys.stderr = old_stderr
        self.assertEqual(ask("checkHostname", None), backend.check_hostname(""))   # undefined is ""
        self.assertIsInstance(QJSValue(1), QJSValue)

    def test_rejected_start_says_why_every_time(self):
        inst = self.installer()
        inst.startInstall(dict(self.GOOD, username="root"))
        self.assertEqual(inst.installState, "idle")
        self.assertIn("system uses", inst.installError)
        inst.startInstall(dict(self.GOOD, username="root"))
        self.assertEqual(len(inst.notices), 2)             # a notice each time, not only on a change
        inst.startInstall(dict(self.GOOD, mode=""))
        self.assertIn("erase", inst.installError)
        inst.startInstall(None)
        self.assertEqual(inst.installState, "idle")
        self.assertEqual(len(inst.notices), 4)
        inst.startInstall(dict(self.GOOD, size_gb=500))
        self.assertIn("Only 238 GB", inst.installError)

    def test_demo_installation_lifecycle(self):
        from luna_installer import demo as demo_data
        inst = self.installer()
        states, seen = [], []
        inst.installStateChanged.connect(lambda: states.append(inst.installState))
        inst.installFinished.connect(lambda ok, text: seen.append((ok, inst.resultMok, inst.resultDetails, text)))
        self.assertEqual(inst.installState, "idle")
        old = demo_data.TICK_MS
        demo_data.TICK_MS = 1
        try:
            inst.startInstall(self.GOOD)
            self.assertEqual((inst.installState, inst.installing, inst.installError), ("running", True, ""))
            inst.startInstall(self.GOOD)                    # a second one is refused
            self.assertIn("already running", inst.notices[-1])
            self.assertEqual(inst.installState, "running")
            self.assertTrue(spin(lambda: inst.installState == "done", 60))
        finally:
            demo_data.TICK_MS = old
        self.assertEqual(states, ["running", "done"])
        ok, mok, details, text = seen[0]
        self.assertTrue(ok)
        self.assertEqual(mok, "40718263")                   # set before installFinished
        self.assertNotIn("40718263", details)
        self.assertIn("firmware boot menu", details)
        self.assertEqual(text, details)
        self.assertFalse(inst.installing)
        inst.startInstall(self.GOOD)                        # after the end: back to the summary first
        self.assertEqual(inst.installState, "done")
        inst.resetInstall()
        self.assertEqual((inst.installState, inst.resultMok, inst.resultDetails), ("idle", "", ""))

    def test_failure_is_never_undefined(self):
        inst = self.installer()
        inst._setState("running")
        inst._finish(False, "")
        self.assertEqual((inst.installState, inst.resultMok, inst.resultDetails), ("failed", "", ""))
        inst.resetInstall()
        self.assertEqual(inst.installState, "idle")
        inst._setState("running")
        inst._finish(False, "ERROR: boom")
        self.assertEqual(inst.resultDetails, "ERROR: boom")
        inst._finish(True, "late")                          # one end only
        self.assertEqual(inst.installState, "failed")

    def test_run_reports_a_program_that_cannot_start_or_crashes(self):
        inst = self.installer()
        got = []
        inst._run(["/nonexistent/program", "x"], lambda code, out: got.append((code, out)))
        self.assertTrue(spin(lambda: got, 10))
        self.assertEqual(got[0][0], -1)
        self.assertIn("Could not start program", got[0][1])
        time.sleep(0.1)
        spin(lambda: False, 0.2)
        self.assertEqual(len(got), 1)                       # once
        crash = []
        inst._run(["sh", "-c", "echo before; kill -SEGV $$"], lambda code, out: crash.append((code, out)))
        self.assertTrue(spin(lambda: crash, 10))
        self.assertNotEqual(crash[0][0], 0)
        self.assertIn("before", crash[0][1])
        self.assertIn("stopped unexpectedly", crash[0][1])
        ok = []
        inst._run(["sh", "-c", "echo fine"], lambda code, out: ok.append((code, out.strip())))
        self.assertTrue(spin(lambda: ok, 10))
        self.assertEqual(ok[0], (0, "fine"))

    def test_a_slot_that_fails_shows_a_notice_not_a_crash(self):
        inst = self.installer()
        inst._checks["boom"] = lambda *a: 1 / 0
        before = len(self.app.FAULTS)
        old_stderr, sys.stderr = sys.stderr, open(os.devnull, "w")
        try:
            inst.evaluate("boom", [], None)               # the check fails: no answer, no notice
            self.assertEqual(inst.notices, [])
            inst._fault("somewhere")
            inst._fault("somewhere")
        finally:
            sys.stderr.close()
            sys.stderr = old_stderr
        self.assertGreater(len(self.app.FAULTS), before)
        self.assertEqual(len(inst.notices), 1)              # one notice per place
        self.assertIn("went wrong", inst.notices[0])
        del self.app.FAULTS[before:]

    def test_keyboard_is_written_by_one_process(self):
        """kxkbrc is written by one sh, call after call (separate processes race),
        then the desktop is told; a layout without Latin letters comes with US."""
        from unittest import mock
        inst = self.app.Installer("install", False)
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "log")
            for tool in ("kwriteconfig6", "dbus-send"):
                path = os.path.join(tmp, tool)
                with open(path, "w") as f:
                    f.write('#!/bin/sh\nprintf "%s" "$(basename "$0")" >> ' + log + '\nfor a; do printf "|%s" "$a" >> ' + log + '; done\necho >> ' + log + '\n')
                os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
            calls = []
            env = {"PATH": tmp + os.pathsep + os.environ["PATH"], "XDG_SESSION_TYPE": "wayland"}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(self.app.QProcess, "startDetached", lambda *a: calls.append(a) or (True, 1)):
                inst.setKeyboard("ru")
                inst.setKeyboard("de")
            self.assertEqual(len(calls), 2)                  # one process each
            for (program, args), layout in zip(calls, ("us,ru", "de")):
                self.assertEqual(program, "sh")
                self.assertEqual(args[:1], ["-c"])
                self.assertEqual(args[2], "sh")
                self.assertEqual(args[3], layout)
                subprocess.run(["sh", "-c"] + args[1:2] + args[2:], check=True, env=dict(os.environ, **env))
            with open(log) as f:
                lines = f.read().splitlines()
            keys = [l.split("|")[6] for l in lines if l.startswith("kwriteconfig6")]
            self.assertEqual(keys, ["LayoutList", "VariantList", "Options", "ResetOldOptions", "Use"] * 2)
            first = lines[:6]
            self.assertTrue(first[0].endswith("|us,ru"))        # LayoutList
            self.assertTrue(first[1].endswith("|,"))            # VariantList
            self.assertTrue(first[2].endswith("|grp:alt_shift_toggle"))
            self.assertTrue(first[5].startswith("dbus-send"))   # told only after the file is written
            self.assertTrue(lines[8].endswith("|"))              # de: no options left over


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class InstallerRun(unittest.TestCase):
    """The installation as a run apart from the window: started, followed in its
    state directory, found again, stopped (tests/behaviour-test.py does the same
    through the whole window and a stand-in install.sh)."""

    GOOD = InstallerBehaviour.GOOD

    @classmethod
    def setUpClass(cls):
        qt_app()
        from luna_installer import app
        cls.app = app

    def setUp(self):
        from unittest import mock
        self.state = tempfile.mkdtemp(prefix="luna-state-")
        self.tmp = tempfile.mkdtemp(prefix="luna-tmp-")
        self.patches = [mock.patch.dict(os.environ, {"FBS_STATE_DIR": self.state}),
                        mock.patch.object(self.app, "POLL_MS", 20),
                        mock.patch.object(tempfile, "tempdir", self.tmp)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        import shutil
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.state, ignore_errors=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def installer(self, demo=True):
        inst = self.app.Installer("install", demo)
        inst.notices, inst.states, inst.finished = [], [], []
        inst.notice.connect(inst.notices.append)
        inst.installStateChanged.connect(lambda: inst.states.append(inst.installState))
        inst.installFinished.connect(lambda ok, text: inst.finished.append((ok, text)))
        return inst

    def status(self, **kw):
        with open(os.path.join(self.state, "status"), "w") as f:
            f.write("".join("%s=%s\n" % kv for kv in kw.items()))

    def dead_pid(self):
        p = subprocess.Popen(["sh", "-c", "exit 0"])
        p.wait()
        return p.pid

    def test_a_start_that_fails_ends_cleanly_and_leaves_no_answers(self):
        """doas that cannot run: the page says so (not a silent wait), and the
        answers file with its passwords is gone."""
        inst = self.installer(False)
        inst._asRoot, inst._testing = ["/nonexistent/doas"], False
        inst.startInstall(self.GOOD)
        self.assertEqual(inst.installState, "running")
        self.assertTrue(spin(lambda: inst.installState == "failed", 10))
        self.assertTrue(inst.resultDetails.startswith("The installation did not start: Could not start doas"), inst.resultDetails)
        self.assertEqual(inst.resultCleanup, "Nothing was changed on the disk.")
        self.assertEqual(inst.states, ["running", "failed"])
        self.assertEqual(len(inst.finished), 1)
        self.assertEqual([d for d in os.listdir(self.tmp) if d.startswith("luna-installer-")], [])
        self.assertIsNone(inst._tmp)

    def test_a_start_that_never_shows_up_ends_after_the_wait(self):
        """The launcher said nothing and no status came: the end is 'did not start', not a wait for ever."""
        from unittest import mock
        inst = self.installer(False)
        inst._asRoot, inst._testing = [], True            # (starts install.sh in the background: there is none)
        with mock.patch.object(self.app.backend, "START_WAIT_S", 0.3), \
                mock.patch.object(self.app, "INSTALL_SH", "/nonexistent/install.sh"):
            inst.startInstall(self.GOOD)
            self.assertTrue(spin(lambda: inst.installState == "failed", 10))
        self.assertIn("did not start", inst.resultDetails)
        self.assertEqual([d for d in os.listdir(self.tmp) if d.startswith("luna-installer-")], [])

    def test_following_a_run_in_the_state_directory(self):
        inst = self.installer()
        self.status(run="r1", pid=os.getpid(), state="running", mode="erase", disk="nda0")
        with open(os.path.join(self.state, "out"), "wb") as f:
            f.write(b"==== Partitioning nda0 ====\n  -> d\xc3")                # (cut in the middle of the e with an accent)
        inst._statusKnown({"kind": "busy", "pid": os.getpid(), "run": "r1"})
        self.assertEqual(inst.installState, "idle")                     # (until its run is found)
        self.assertTrue(spin(lambda: inst.installState == "running", 5))
        self.assertTrue(spin(lambda: "==== Partitioning nda0 ====" in inst.logText, 5))
        self.assertEqual((inst.runMode, inst.runDisk), ("erase", "nda0"))
        self.assertIn("disk stays erased", inst.stopWording)
        self.assertGreater(inst.fraction, 0)
        self.assertNotIn("  -> d", inst.logText)              # the unfinished line waits for its end
        with open(os.path.join(self.state, "out"), "ab") as f:
            f.write(b"\xa9but\n")
        self.assertTrue(spin(lambda: "  -> d\u00e9but" in inst.logText, 5))
        # the run ends: its result is the last page
        with open(os.path.join(self.state, "result"), "w") as f:
            f.write(demo.RESULT % inst.distro)
        self.status(run="r1", pid=self.dead_pid(), state="done", mode="erase", disk="nda0", exit=0)
        self.assertTrue(spin(lambda: inst.installState == "done", 5))
        self.assertEqual((inst.resultMok, inst.states), ("40718263", ["running", "done"]))
        self.assertEqual(inst.finished[0][0], True)

    def test_a_run_that_ends_in_failure_says_what_became_of_the_disk(self):
        inst = self.installer()
        self.status(run="r2", pid=os.getpid(), state="running", mode="alongside", disk="nda0")
        with open(os.path.join(self.state, "out"), "w") as f:
            f.write("==== Partitioning nda0 ====\nERROR: the disk is on fire\n")
        inst._statusKnown({"kind": "busy", "pid": os.getpid(), "run": "r2"})
        self.assertTrue(spin(lambda: inst.installState == "running", 5))
        self.status(run="r2", pid=self.dead_pid(), state="failed", mode="alongside", disk="nda0", exit=1,
                    cleanup="partial", left="nda0p5 nda0p6")
        self.assertTrue(spin(lambda: inst.installState == "failed", 5))
        self.assertEqual(inst.resultDetails, "The installation stopped with an error: the disk is on fire")
        self.assertIn("nda0p5, nda0p6", inst.resultCleanup)
        self.assertIn("ERROR: the disk is on fire", inst.resultLogTail)       # (no log file: what it printed)

    def test_a_run_whose_process_is_gone_is_a_crash(self):
        inst = self.installer()
        self.status(run="r3", pid=os.getpid(), state="running", mode="alongside", disk="nda0")
        inst._statusKnown({"kind": "busy", "pid": os.getpid(), "run": "r3"})
        self.assertTrue(spin(lambda: inst.installState == "running", 5))
        self.status(run="r3", pid=self.dead_pid(), state="running", mode="alongside", disk="nda0")      # (killed)
        self.assertTrue(spin(lambda: inst.installState == "failed", 5))
        self.assertIn("no longer running", inst.resultDetails)
        self.assertNotIn("Nothing is lost", inst.resultCleanup)         # not known: not claimed
        self.assertIn("Back to the disk", inst.resultCleanup)

    def test_an_ended_status_is_final_only_with_its_process_gone(self):
        """done with the process still there: wait a moment (cleanup may still run)."""
        inst = self.installer()
        self.status(run="r4", pid=os.getpid(), state="running", mode="alongside", disk="nda0")
        inst._statusKnown({"kind": "busy", "pid": os.getpid(), "run": "r4"})
        spin(lambda: inst._attached, 5)
        self.status(run="r4", pid=os.getpid(), state="done", exit=0)     # (the pid of this program: alive)
        spin(lambda: False, 0.15)
        self.assertEqual(inst.installState, "running")
        self.status(run="r4", pid=self.dead_pid(), state="done", exit=0)
        self.assertTrue(spin(lambda: inst.installState == "done", 5))

    def test_status_at_start(self):
        inst = self.installer()
        self.status(run="old", pid=self.dead_pid(), state="running", mode="alongside", disk="nda0")
        inst._statusKnown({"kind": "crashed", "run": "old"})
        self.assertEqual(inst.leftover, {"disk": "nda0", "mode": "alongside", "run": "old"})
        self.assertEqual(inst.installState, "idle")
        self.assertTrue(inst.probing)                                    # (and the probe goes on)
        inst.clearLeftover()
        self.assertEqual(inst.leftover, {})
        inst2 = self.installer()
        inst2._statusKnown({"kind": "ended", "run": "x", "state": "done", "exit": 0})
        self.assertEqual((inst2.installState, inst2.leftover, inst2._lastRunId), ("idle", {}, "x"))
        inst3 = self.installer()
        inst3._statusKnown(backend.parse_run_state("install.sh: unknown option --status"))   # an older install.sh
        self.assertEqual((inst3.installState, inst3.probing), ("idle", True))

    def test_a_probe_that_meets_the_installation_keeps_what_was_known(self):
        inst = self.installer()
        inst._probeDone(0, demo.PROBE)
        self.assertEqual(inst.defaultDiskName, "nda0")
        self.status(run="r5", pid=os.getpid(), state="running", mode="alongside", disk="nda0")
        inst._probeDone(0, "busy\t%d\tr5\n" % os.getpid())
        self.assertEqual(inst.defaultDiskName, "nda0")                  # not wiped
        self.assertEqual(len(inst.probe["disks"]), 2)
        self.assertTrue(spin(lambda: inst.installState == "running", 5))    # and it follows the run
        # the run that has just ended may still hold its lock for a moment: not attached again
        inst2 = self.installer()
        inst2._lastRunId = "r6"
        inst2._probeDone(0, "busy\t1\tr6\n")
        self.assertEqual(inst2.installState, "idle")
        self.assertTrue(inst2.probing)                                  # (it asks again in a second)

    def test_a_lock_without_a_live_run_is_not_followed(self):
        """A --cleanup holds the lock too, and the status of the run before it is
        still in the state directory: that is not a run to show."""
        from unittest import mock
        for status in (dict(run="old", pid=self.dead_pid(), state="done", exit=0),             # ended
                       dict(run="old", pid=self.dead_pid(), state="running"),                  # crashed
                       dict(run="old", pid=os.getpid(), state="done", exit=0)):                # ended, process still there
            inst = self.installer()
            self.status(**status)
            with mock.patch.object(self.app.backend, "START_WAIT_S", 0.2):
                inst._statusKnown({"kind": "busy", "pid": 0, "run": "old"})
                spin(lambda: False, 0.5)
            self.assertEqual((inst.installState, inst.states, inst.finished), ("idle", [], []), status)
            self.assertTrue(inst.probing, status)                        # (it looked at the computer instead)
            self.assertFalse(inst._pollTimer.isActive())

    def test_refused_while_another_runs(self):
        """refused.NONCE: its message, then the running one is followed."""
        inst = self.installer()
        self.status(run="other", pid=os.getpid(), state="running", mode="alongside", disk="nda0")
        inst._asRoot, inst._testing = [], True
        from unittest import mock
        with mock.patch.object(self.app.backend, "launch_command", lambda *a, **k: ["true"]):
            inst._demo = False
            inst.startInstall(self.GOOD)
            inst._demo = True
        nonce = inst._nonce
        with open(os.path.join(self.state, "refused." + nonce), "w") as f:
            f.write("Another installation is running (pid %d).\n" % os.getpid())
        self.assertTrue(spin(lambda: inst.notices and "Another installation is running" in inst.notices[-1], 5))
        self.assertTrue(spin(lambda: inst._attached and inst._runId == "other", 5))
        self.assertEqual(inst.installState, "running")
        self.assertIsNone(inst._tmp)                                     # install.sh never read the answers
        self.assertEqual([d for d in os.listdir(self.tmp) if d.startswith("luna-installer-")], [])
        inst._pollTimer.stop()

    def test_nothing_ends_the_program_while_installing(self):
        inst = self.installer()
        asked = []
        inst.stopAsked.connect(lambda: asked.append(1))
        old = demo.TICK_MS
        demo.TICK_MS = 60000          # (a run that does not end by itself)
        try:
            inst.startInstall(self.GOOD)
            inst.reboot()
            inst.poweroff()
            self.assertEqual(len(asked), 2)
            self.assertEqual(inst.installState, "running")
            inst.stopInstall()
            self.assertEqual(inst.installState, "stopping")
            inst.stopInstall()                                           # (once)
            self.assertTrue(spin(lambda: inst.installState == "failed", 10))
        finally:
            demo.TICK_MS = old
        self.assertEqual(inst.states, ["running", "stopping", "failed"])
        self.assertEqual(inst.resultDetails, "You stopped the installation.")
        self.assertEqual(inst.resultCleanup, "Nothing is lost: the partitions the installer had made were removed.")
        self.assertIn("Stopping the installation", inst.resultLogTail)
        inst.resetInstall()
        self.assertEqual((inst.installState, inst.resultCleanup, inst.resultLogTail), ("idle", "", ""))

    def test_stop_before_the_run_shows_itself(self):
        """Stop pressed while install.sh is still starting is carried out as soon as it shows itself."""
        inst = self.installer()
        inst._asRoot, inst._testing = [], True
        from unittest import mock
        stops = []
        with mock.patch.object(self.app.backend, "launch_command", lambda *a, **k: ["true"]):
            inst._demo = False
            inst.startInstall(self.GOOD)
            inst._demo = True
        inst._doStop = lambda: stops.append(1)
        inst.stopInstall()
        self.assertEqual((inst.installState, stops), ("stopping", []))
        self.status(run=inst._nonce, pid=os.getpid(), state="running", mode="alongside", disk="nda0")
        self.assertTrue(spin(lambda: stops, 5))
        inst._pollTimer.stop()

    def test_a_stop_before_a_refusal_is_not_carried_out_on_the_other_run(self):
        """Stop pressed while install.sh is still starting, then the start is refused
        because another installation runs: the Stop was for this window's own start,
        so --stop must not be run on the installation it now follows."""
        from unittest import mock
        inst = self.installer()
        inst._asRoot, inst._testing = [], True
        self.status(run="other", pid=os.getpid(), state="running", mode="erase", disk="nda0")
        with mock.patch.object(self.app.backend, "launch_command", lambda *a, **k: ["true"]):
            inst._demo = False
            inst.startInstall(self.GOOD)
            inst._demo = True
        stops = []
        inst._doStop = lambda: stops.append(1)
        inst.stopInstall()
        self.assertEqual((inst.installState, stops), ("stopping", []))
        with open(os.path.join(self.state, "refused." + inst._nonce), "w") as f:
            f.write("Another installation is running (pid %d).\n" % os.getpid())
        self.assertTrue(spin(lambda: inst._attached and inst._runId == "other", 5))
        spin(lambda: False, 0.3)
        self.assertEqual(stops, [], "--stop was run on an installation this window did not start")
        self.assertEqual(inst.installState, "running")
        inst._pollTimer.stop()

    def test_the_log_view_changes_a_few_times_a_second(self):
        inst = self.installer()
        changes = []
        inst.logChanged.connect(lambda: changes.append(1))
        before = len(changes)
        for i in range(400):
            inst._feedLines(["line %d" % i])
        spin(lambda: False, 0.1)
        self.assertLessEqual(len(changes) - before, 2)                   # not 400
        spin(lambda: False, 0.4)
        self.assertIn("line 399", inst.logText)                          # and the last one gets there
        self.assertEqual(len(inst.logText.splitlines()), self.app.LOG_SHOWN)
        self.assertEqual(len(inst.fullLogText.splitlines()), 400)

    def test_minutes_without_output(self):
        inst = self.installer()
        quiet = []
        inst.quietChanged.connect(lambda: quiet.append(inst.quietMinutes))
        self.status(run="r7", pid=os.getpid(), state="running", mode="alongside", disk="nda0")
        inst._statusKnown({"kind": "busy", "pid": os.getpid(), "run": "r7"})
        self.assertTrue(spin(lambda: inst._attached, 5))
        self.assertEqual(inst.quietMinutes, 0)
        inst._lastOutput -= 135
        self.assertTrue(spin(lambda: inst.quietMinutes == 2, 5))
        inst._feedLines(["something"])                                   # output: back to nothing
        self.assertEqual(inst.quietMinutes, 0)
        self.assertEqual(quiet, [2, 0])
        inst._pollTimer.stop()

    def test_cleanup_takes_only_a_disk_name(self):
        inst = self.installer()
        for bad in ("", "nda0; rm -rf /", "../nda0", "nda0 da0", "0nda"):
            inst.cleanupDisk(bad)
            self.assertFalse(inst.cleanupBusy, bad)


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class QmlRoundTrip(unittest.TestCase):
    """A real QML engine asking the real Installer through Main.qml's own ask()."""

    @classmethod
    def setUpClass(cls):
        qt_app()
        from luna_installer import app
        cls.app = app

    def test_ask_round_trip(self):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtQml import QQmlComponent, QQmlEngine
        with open(os.path.join(QML_DIR, "Main.qml"), encoding="utf-8") as f:
            ask = re.search(r"    function ask\(name\) \{.*?\n    \}\n", f.read(), re.S).group(0)
        qml = ("import QtQml\nQtObject {\n" + ask + """
            property string user: "root"
            property string pw: "Correct-Horse-9"
            property string text: ""
            readonly property var userErr: ask("checkUsername", user)
            readonly property var level: ask("strength", pw)
            readonly property var plain: ask("isAscii", pw)
            readonly property var mok: ask("mokCode", text)
            readonly property var rest: ask("withoutMok", text)
            readonly property var nothing: ask("noSuchCheck", pw)
        }
        """).encode()
        inst = self.app.Installer("install", True)
        engine = QQmlEngine()
        engine.rootContext().setContextProperty("installer", inst)
        comp = QQmlComponent(engine)
        comp.setData(qml, QUrl("round-trip.qml"))
        obj = comp.create()
        self.assertIsNotNone(obj, [e.toString() for e in comp.errors()])
        self.assertIn("system uses", obj.property("userErr"))            # checkUsername("root")
        obj.setProperty("user", "alex")                                   # bindings ask again
        self.assertEqual(obj.property("userErr"), "")
        self.assertEqual(obj.property("level"), 3)
        obj.setProperty("pw", "abc")
        self.assertEqual(obj.property("level"), 0)
        self.assertIs(obj.property("plain"), True)
        obj.setProperty("pw", "pässword")
        self.assertIs(obj.property("plain"), False)
        self.assertIsNone(obj.property("nothing"))
        self.assertEqual(obj.property("mok"), "")
        obj.setProperty("text", demo.RESULT % inst.distro)               # (the demo's MOK paragraph)
        self.assertEqual(obj.property("mok"), "40718263")
        self.assertNotIn("40718263", obj.property("rest"))
        self.assertIn("firmware boot menu", obj.property("rest"))
        obj.deleteLater()


if __name__ == "__main__":
    unittest.main(verbosity=1)
