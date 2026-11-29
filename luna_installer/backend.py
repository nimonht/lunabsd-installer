"""The installer's logic, without any user interface.

Everything here is plain Python (no Qt) so that it can be tested anywhere
(tests/installer-test.py). The real work is done by install.sh; this module
reads what install.sh --probe reports, checks the answers the same way
install.sh does, writes them as an answers file, and turns install.sh's
output into progress.
"""

import os
import re
import shlex

# This program (lunabsd-installer: luna_installer/, qml/, luna-wifi), and the
# LunaBSD tree it is part of (its installer/; install.sh, distro.conf, lib/,
# branding/ there). LUNABSD_TREE=DIR names the tree, e.g. when running from a
# checkout of lunabsd-installer of its own.
INSTALLER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.environ.get("LUNABSD_TREE") or os.path.dirname(INSTALLER)


# ------------------------------------------------------------- identity ---

def read_conf(path):
    """KEY="value" lines of a plain sh file (distro.conf)."""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r'^([A-Z_][A-Z0-9_]*)="([^"]*)"', line.strip())
                if m:
                    out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def read_distro(repo=REPO):
    d = {"DISTRO_NAME": "LunaBSD", "DISTRO_ID": "lunabsd", "DISTRO_VERSION": "",
         "DISTRO_CODENAME": "", "DISTRO_TAGLINE": "", "DISTRO_URL": "", "ISO_LABEL": "LUNABSD"}
    d.update(read_conf(os.path.join(repo, "distro.conf")))
    return d


def read_wizard_tables(repo=REPO):
    """Languages and keyboard layouts, from lib/wizard.sh (one list for the
    text and the graphical installer)."""
    with open(os.path.join(repo, "lib", "wizard.sh"), encoding="utf-8") as f:
        text = f.read()

    def table(name):
        m = re.search(name + r"='(.*?)'", text, re.S)
        rows = []
        for line in (m.group(1) if m else "").splitlines():
            parts = line.split("|")
            if len(parts) == 3:
                rows.append(parts)
        return rows

    langs = [{"code": c, "locale": l, "label": n} for c, l, n in table("WIZ_LANGS")]
    layouts = [{"xkb": x, "keymap": k, "label": n} for x, k, n in table("WIZ_LAYOUTS")]
    return langs, layouts


def read_timezones(path="/usr/share/zoneinfo/zone1970.tab"):
    """[{zone, region, city, comment}] sorted by region and city; UTC first."""
    zones = [{"zone": "UTC", "region": "UTC", "city": "UTC (Coordinated Universal Time)", "comment": ""}]
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("#") or not line.strip():
                    continue
                cols = line.rstrip("\n").split("\t")
                if len(cols) < 3:
                    continue
                zone = cols[2]
                region, _, city = zone.partition("/")
                zones.append({"zone": zone, "region": region, "city": city.replace("_", " "),
                              "comment": cols[3] if len(cols) > 3 else ""})
    except OSError:
        pass
    zones[1:] = sorted(zones[1:], key=lambda z: (z["region"], z["city"]))
    return zones


# Time zone to preselect for a language (the user can always change it).
LANG_ZONES = {
    "vi": "Asia/Ho_Chi_Minh", "de": "Europe/Berlin", "fr": "Europe/Paris", "es": "Europe/Madrid",
    "pt-br": "America/Sao_Paulo", "pt": "Europe/Lisbon", "it": "Europe/Rome", "nl": "Europe/Amsterdam",
    "pl": "Europe/Warsaw", "cs": "Europe/Prague", "sv": "Europe/Stockholm", "tr": "Europe/Istanbul",
    "ru": "Europe/Moscow", "uk": "Europe/Kyiv", "zh-cn": "Asia/Shanghai", "zh-tw": "Asia/Taipei",
    "ja": "Asia/Tokyo", "ko": "Asia/Seoul",
}

# Keyboard layout to preselect for a language.
LANG_LAYOUTS = {
    "de": "de", "fr": "fr", "es": "es", "pt-br": "br", "pt": "pt", "it": "it", "nl": "us",
    "pl": "pl", "cs": "cz", "sv": "se", "tr": "tr", "ru": "ru", "uk": "ua", "ja": "jp",
}

# Input methods suggested for a language (same as wiz_suggest_im).
LANG_IMS = {"vi": "vi", "zh-cn": "zh-cn", "zh-tw": "zh-tw", "ja": "ja", "ko": "ko"}


# Layouts of WIZ_LAYOUTS (lib/wizard.sh) that cannot type Latin letters. In
# the live session they come with US English and a key combination to switch,
# so the Latin login name, computer name and Wi-Fi password can still be typed.
# (jp is not here: it types Latin letters.)
NON_LATIN_LAYOUTS = {"ru", "ua", "gr"}


def live_keyboard(xkb):
    """(layout, variant, options) for the live session (setxkbmap, kxkbrc)."""
    layout, variant = ("us", "intl") if xkb == "us-intl" else (xkb, "")
    if layout in NON_LATIN_LAYOUTS:
        return "us," + layout, ",", "grp:alt_shift_toggle"
    return layout, variant, ""


# ---------------------------------------------------------------- probe ---

def _yes(v):
    return v == "yes"


def parse_probe(text):
    """The tab-separated lines of install.sh --probe -> a dict."""
    p = {"distro": {}, "hw": {}, "report": [], "disks": [], "boot": {}, "other": {},
         "bitlocker": False, "min_gb": 30, "net": None, "busy": None, "stale": [],
         "secureboot": {"state": "unsupported", "plan": "none", "why": ""}}
    for line in text.splitlines():
        f = line.split("\t")
        kind = f[0]
        if kind == "distro" and len(f) >= 3:
            p["distro"] = {"name": f[1], "version": f[2]}
        elif kind == "hw" and len(f) >= 3:
            p["hw"][f[1]] = f[2]
        elif kind == "report" and len(f) >= 3:
            p["report"].append({"status": f[1], "text": f[2]})
        elif kind == "min_gb" and len(f) >= 2 and f[1].isdigit():
            p["min_gb"] = int(f[1])
        elif kind == "bitlocker" and len(f) >= 2:
            p["bitlocker"] = _yes(f[1])
        elif kind == "net" and len(f) >= 2:
            p["net"] = _yes(f[1])
        elif kind == "disk" and len(f) >= 11:
            size = int(f[2]) if f[2].isdigit() else 0
            free = int(f[7]) if f[7].isdigit() else 0
            p["disks"].append({
                "name": f[1], "bytes": size, "gb": size // 1073741824, "descr": f[3].strip(),
                "removable": _yes(f[4]), "contents": f[5].strip(), "efi": f[6].strip(),
                "free_bytes": free, "free_gb": free // 1073741824,
                "alongside": _yes(f[8]), "why": f[9], "windows": _yes(f[10]),
            })
        elif kind == "boot" and len(f) >= 9:
            p["boot"][f[1]] = {"limine": f[2], "sdboot": _yes(f[3]), "refind": _yes(f[4]),
                               "grub": _yes(f[5]), "windows": _yes(f[6]),
                               "chain": f[7], "default": f[8]}
        elif kind == "other" and len(f) >= 4:
            p["other"][f[1]] = {"name": f[2], "chainable": _yes(f[3])}
        elif kind == "secureboot" and len(f) >= 3:
            p["secureboot"] = {"state": f[1], "plan": f[2], "why": f[3] if len(f) > 3 else ""}
        elif kind == "busy":
            # an installation holds the lock: install.sh --probe says only this
            p["busy"] = {"pid": int(f[1]) if len(f) > 1 and f[1].isdigit() else 0,
                         "run": f[2] if len(f) > 2 else ""}
        elif kind == "stale" and len(f) >= 6:
            # what an installation that did not finish left on a disk
            size = int(f[3]) if f[3].isdigit() else 0
            p["stale"].append({"disk": f[1], "part": f[2], "bytes": size, "gb": size // 1073741824,
                               "label": f[4], "kind": f[5]})
    return p


def stale_by_disk(stale, disks=()):
    """The stale partitions of a probe, per disk, for the Disk page:
    [{disk, descr, gb, parts, unknown}] in the order install.sh named the
    disks. parts: unfinished or empty ones of ours (can be removed; gb is
    their size together); unknown: ours by name but not to be inspected
    (encrypted, damaged): never removed by the installer."""
    descr = {d["name"]: d["descr"] for d in disks}
    out = {}
    for s in stale:
        e = out.setdefault(s["disk"], {"disk": s["disk"], "descr": descr.get(s["disk"], ""),
                                       "gb": 0, "bytes": 0, "parts": [], "unknown": []})
        if s["kind"] in ("unfinished", "empty"):
            e["parts"].append(s["part"])
            e["bytes"] += s["bytes"]
        else:
            e["unknown"].append(s["part"])
    for e in out.values():
        e["gb"] = max(1, round(e.pop("bytes") / 1073741824)) if e["parts"] else 0
    return list(out.values())


def probe_error(code, out):
    """What to tell the user when install.sh --probe ended with a non-zero
    exit code (even if it printed some facts first: they cannot be trusted)."""
    lines = [l.strip() for l in out.splitlines() if l.strip() and "\t" not in l]
    errors = [l for l in lines if l.startswith("ERROR")]
    detail = re.sub(r"^ERROR:?\s*", "", (errors or lines or [""])[-1])
    if detail:
        return "The check of this computer did not finish: %s" % detail
    return "The check of this computer did not finish (error code %d)." % code


def secureboot_summary(sb, distro_name="LunaBSD"):
    """What happens with Secure Boot, in words: {"status": OK/NOTE/NO or
    "" (nothing to say), "short": for the summary, "text": the full
    sentence}. Mirrors install.sh's plan_text."""
    state, plan = sb.get("state", "unsupported"), sb.get("plan", "none")
    if plan == "shim":
        return {"status": "OK", "short": "Stays on; you confirm this computer's key once at the first start",
                "text": "Secure Boot is on, and stays on: %s starts through a boot program signed by "
                        "Microsoft. At the first start a blue screen asks you once to confirm this computer's "
                        "key with a code, shown at the end of the installation." % distro_name}
    if plan == "own":
        return {"status": "OK", "short": "Setup Mode: this computer's own keys are enrolled, with Microsoft's",
                "text": "The firmware is in Secure Boot Setup Mode: this computer gets its own keys, next to "
                        "Microsoft's (so Windows and graphics cards keep working), and Secure Boot is on "
                        "from the next start."}
    if state == "on":
        why = sb.get("why") or "it cannot be kept"
        return {"status": "NO", "short": "Must be switched off in the firmware settings (%s)" % why,
                "text": "Secure Boot is on but cannot be kept (%s). Switch it off in the firmware settings, "
                        "or %s will not start." % (why, distro_name)}
    if state == "off":
        return {"status": "NOTE", "short": "Off (it can be switched on later: doas secureboot enable)",
                "text": "Secure Boot is off. %s starts with it off; to switch it on later, run "
                        "doas secureboot enable first." % distro_name}
    return {"status": "", "short": "", "text": ""}


def mok_code(text):
    """The code install.sh asks to type in MokManager, or ""."""
    m = re.search(r"type this code[^\n]*\n\s*\n?\s*(\d{8})\s*$", text, re.M)
    return m.group(1) if m else ""


def drop_mok(text):
    """The final message without its MokManager paragraph (the installer
    shows the steps and the code on their own)."""
    out = re.sub(r"Secure Boot stays on\. Once, at the first start.*?then choose Reboot\.[^\n]*\n*", "", text, flags=re.S)
    return out.strip()


def default_disk(disks, min_gb=0):
    """The disk to preselect: the largest built-in one, never a USB drive
    (often the backup the README asked for), as install.sh does; none that
    is too small."""
    big = [d for d in disks if d["gb"] >= min_gb]
    fixed = [d for d in big if not d["removable"]]
    pool = fixed or big
    return max(pool, key=lambda d: d["bytes"])["name"] if pool else ""


def boot_places(boot, distro_name="LunaBSD"):
    """Where the new system will be reachable from, in words (side by side)."""
    out = []
    if boot.get("limine") == "locked":
        out.append("your Limine menu, after one command in Linux (shown at the end)")
    elif boot.get("limine") == "yes":
        out.append("an entry in your Limine menu")
    if boot.get("sdboot"):
        out.append("an entry in your systemd-boot menu")
    if boot.get("refind"):
        out.append("rEFInd finds it by itself")
    if boot.get("grub"):
        out.append("your GRUB menu, after a few commands in Linux (shown at the end)")
    out.append("'FreeBSD' in the firmware boot menu (F12, F11, F8 or Esc right after power-on)")
    if boot.get("chain"):
        out.append("%s's own boot menu: 'Start %s' (key L)" % (distro_name, boot["chain"]))
    return out


# ----------------------------------------------------------- validation ---
# The same rules as install.sh (valid_user, valid_hostname, valid_fullname).

# FreeBSD's own accounts, for when /etc/passwd cannot be read (tests).
SYSTEM_USERS = {
    "root", "toor", "daemon", "operator", "bin", "tty", "kmem", "games", "news", "man", "sshd",
    "smmsp", "mailnull", "bind", "unbound", "proxy", "_pflogd", "_dhcp", "uucp", "pop", "auditdistd",
    "www", "ntpd", "_ypldap", "hast", "tests", "nobody",
}


def system_users(passwd="/etc/passwd"):
    """Accounts the system uses itself (uid below 1000 or 65530 and up), as
    install.sh's valid_user reads them."""
    names = set()
    try:
        with open(passwd, encoding="utf-8", errors="replace") as f:
            for line in f:
                p = line.split(":")
                if len(p) > 2 and p[2].isdigit() and (int(p[2]) < 1000 or int(p[2]) >= 65530):
                    names.add(p[0])
    except OSError:
        return set(SYSTEM_USERS)
    return names or set(SYSTEM_USERS)


def check_fullname(name):
    if not name.strip():
        return "Type your name."
    if any(c in name for c in ':"\\') or any(ord(c) < 32 or ord(c) == 127 for c in name):
        return "The name must not contain a colon (:), a double quote or a backslash."
    return ""


def check_username(name, reserved=None):
    if not name:
        return "Choose a login name."
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,15}", name):
        return "Use lower-case letters, digits, - or _, starting with a letter (at most 16 characters)."
    if name in (SYSTEM_USERS if reserved is None else reserved):
        return "'%s' is a name the system uses itself; choose another one." % name
    return ""


def check_hostname(name):
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,62}[A-Za-z0-9])?", name or ""):
        return "Use letters, digits, dots and dashes, starting and ending with a letter or digit."
    return ""


def check_password(p1, p2, what="password"):
    if not p1:
        return "Choose a %s." % what
    if p1 != p2:
        return "The two %ss are not the same." % what
    return ""


def password_strength(p):
    """0 (weak) .. 3 (strong): a hint, never a rule."""
    if not p:
        return 0
    score = 0
    if len(p) >= 8:
        score += 1
    if len(p) >= 12:
        score += 1
    kinds = sum(bool(re.search(r, p)) for r in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if kinds >= 3:
        score += 1
    return min(score, 3)


def suggest_username(fullname):
    first = (fullname.strip().split() or [""])[0].lower()
    first = re.sub(r"[^a-z0-9_-]", "", first)
    if first and not re.match(r"[a-z_]", first):
        first = "u" + first
    return first[:16]


def is_ascii_printable(s):
    return all(32 <= ord(c) < 127 for c in s)


# --------------------------------------------------------------- answers ---

def sh(value):
    """A value as a single-quoted sh word."""
    return shlex.quote(str(value)) if value != "" else "''"


ANSWER_KEYS = [
    "INSTALL_DISK", "INSTALL_MODE", "ZFS_SIZE_GB", "SWAP_SIZE",
    "USER_FULLNAME", "USERNAME", "USER_PASSWORD", "ROOT_PASSWORD", "HOSTNAME_NEW",
    "ENCRYPT", "ENCRYPT_PASSPHRASE", "TIMEZONE", "RTC_LOCAL", "BOOT_DEFAULT",
    "WIZ_LANG", "KEYBOARD_LAYOUT", "DESKTOP", "INPUT_METHODS", "TERMINAL_STYLE",
    "INSTALL_APPS", "INSTALL_PRINTING", "INSTALL_GAMING", "INSTALL_DEVTOOLS",
    "FIREWALL", "AUTO_SNAPSHOTS", "PKG_BRANCH", "SECURE_BOOT",
]


def build_answers(a):
    """The answers (a dict from the user interface) as the answers file
    install.sh --config reads. Raises ValueError for answers install.sh
    would refuse, so the installer can say what is wrong before starting.

    Keys the user interface passes only to be checked here, never written:
    free_gb (the free space of the chosen disk) and min_gb (the least the
    new system needs)."""
    def yn(v):
        return "yes" if v in (True, "yes") else "no"

    # QML's undefined arrives as None: the same as not answered
    a = {k: v for k, v in a.items() if v is not None}
    disk = a.get("disk", "")
    mode = a.get("mode", "")
    if not disk:
        raise ValueError("No disk was chosen.")
    if mode not in ("erase", "alongside"):
        raise ValueError("Choose whether to erase the disk or install next to the other systems.")
    for check, value in ((check_fullname, a.get("fullname", "")),
                         (check_username, a.get("username", "")),
                         (check_hostname, a.get("hostname", ""))):
        msg = check(value)
        if msg:
            raise ValueError(msg)
    if not a.get("password"):
        raise ValueError("Choose a password.")
    if a.get("encrypt"):
        if not a.get("passphrase"):
            raise ValueError("Choose a passphrase for the disk encryption.")
        if not is_ascii_printable(a["passphrase"]):
            raise ValueError("The disk passphrase may only use letters, digits and simple symbols (no accents or "
                             "other alphabets): it is typed before the computer has loaded your keyboard layout. "
                             "Choose a separate passphrase on the Disk page.")
    size = ""
    if mode == "alongside" and a.get("size_gb"):
        try:
            size = int(float(a["size_gb"]))
            least, free = a.get("min_gb"), a.get("free_gb")
            least = int(float(least)) if least else 0
            free = int(float(free)) if free else 0
        except (TypeError, ValueError, OverflowError):
            raise ValueError("The size for the new system is not a number.") from None
        if size <= 0:
            raise ValueError("The size for the new system must be more than 0 GB.")
        if least and size < least:
            raise ValueError("The new system needs at least %d GB; you chose %d GB." % (least, size))
        if free and size > free:
            raise ValueError("Only %d GB are free on this disk; you chose %d GB. Choose a smaller size." % (free, size))
    desktop = a.get("desktop", "kde")
    if desktop not in ("kde", "hyprland", "both", "none"):
        raise ValueError("Unknown desktop '%s'." % desktop)
    term = a.get("terminal", "fish")
    if term not in ("fish", "zsh", "bash", "none"):
        raise ValueError("Unknown terminal style '%s'." % term)
    ims = [i for i in (a.get("input_methods") or []) if i in ("vi", "zh-cn", "zh-tw", "ja", "ko", "m17n")]
    branch = a.get("pkg_branch", "latest")
    if branch not in ("latest", "quarterly"):
        raise ValueError("Unknown package branch '%s'." % branch)
    if desktop in ("hyprland", "both"):
        branch = "latest"          # Hyprland and Caelestia need it
    secure_boot = a.get("secure_boot", "auto")
    if secure_boot not in ("auto", "off"):
        raise ValueError("Unknown Secure Boot choice '%s'." % secure_boot)

    values = {
        "INSTALL_DISK": disk,
        "INSTALL_MODE": mode,
        "ZFS_SIZE_GB": str(size),
        "SWAP_SIZE": "auto",
        "USER_FULLNAME": a.get("fullname", ""),
        "USERNAME": a["username"],
        "USER_PASSWORD": a["password"],
        "ROOT_PASSWORD": a.get("root_password") or a["password"],
        "HOSTNAME_NEW": a["hostname"],
        "ENCRYPT": yn(a.get("encrypt")),
        "ENCRYPT_PASSPHRASE": a.get("passphrase", "") if a.get("encrypt") else "",
        "TIMEZONE": a.get("timezone", "UTC"),
        "RTC_LOCAL": "auto",
        "BOOT_DEFAULT": "freebsd" if a.get("boot_first") else "keep",
        "WIZ_LANG": a.get("language", "en"),
        "KEYBOARD_LAYOUT": a.get("layout", "us"),
        "DESKTOP": desktop,
        # "none" (not empty): empty would let install.sh suggest some again
        "INPUT_METHODS": " ".join(ims) if ims else "none",
        "TERMINAL_STYLE": term,
        "INSTALL_APPS": yn(a.get("apps", True)),
        "INSTALL_PRINTING": yn(a.get("printing", True)),
        "INSTALL_GAMING": yn(a.get("gaming", False)),
        "INSTALL_DEVTOOLS": yn(a.get("dev", False)),
        "FIREWALL": yn(a.get("firewall", True)),
        "AUTO_SNAPSHOTS": yn(a.get("snapshots", True)),
        "PKG_BRANCH": branch,
        "SECURE_BOOT": secure_boot,
    }
    lines = ["# Answers for install.sh, written by the LunaBSD graphical installer."]
    lines += ["%s=%s" % (k, sh(values[k])) for k in ANSWER_KEYS]
    return "\n".join(lines) + "\n"


def result_details(text, distro_name):
    """install.sh's final message without the lines the installer already
    shows as its heading."""
    drop = {"%s is installed." % distro_name, "Remove the USB stick and restart the computer."}
    lines = [l for l in text.splitlines() if l.strip() not in drop]
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines).rstrip()


# -------------------------------------------------------------- progress ---

# What install.sh and setup.sh print as "==== title ====", with the share of
# the whole installation where each part starts, and friendlier words.
INSTALL_STEPS = [
    ("Partitioning", 0.01, "Preparing the disk"),
    ("Encrypting", 0.02, "Encrypting the disk"),
    ("Creating the ZFS pool", 0.03, "Preparing the disk"),
    ("Downloading and installing FreeBSD", 0.04, "Downloading and installing the base system"),
    ("Configuring the new system", 0.20, "Configuring the new system"),
    ("Creating the user account", 0.21, "Creating your account"),
    ("Copying", 0.22, "Copying the setup tools"),
    ("Installing the desktop", 0.24, "Installing the desktop"),
    # (after the desktop: a stop before it leaves no boot entries behind)
    ("Making it bootable", 0.975, "Making it start"),
    ("Finishing", 0.98, "Finishing"),
]

# setup.sh's stages (in order) and what to call them.
STAGES = [
    ("base", "Setting up packages and updates"), ("drivers", "Installing drivers for your hardware"),
    ("system", "Configuring services and power saving"), ("network", "Setting up the network"),
    ("zfs", "Setting up snapshots"), ("audio", "Setting up sound"),
    ("desktop", "Installing fonts and the login screen"), ("kde", "Installing KDE Plasma (the longest part)"),
    ("hyprland", "Installing Hyprland"), ("caelestia", "Building the Caelestia shell"),
    ("branding", "Applying the LunaBSD look"), ("terminal", "Setting up the terminal"),
    ("input", "Setting up input methods"), ("printing", "Setting up printing"),
    ("apps", "Installing apps"), ("gaming", "Installing gaming tools"),
    ("security", "Setting up the firewall"), ("finish", "Finishing the desktop"),
]
DESKTOP_START, DESKTOP_END = 0.24, 0.97


class Progress:
    """Feed install.sh output line by line; read .fraction and .title."""

    def __init__(self):
        self.fraction = 0.0
        self.title = "Starting"
        self.detail = ""
        self._stage = None
        self._span = (0.0, 0.0)
        self._base_part = 0

    def _set(self, value):
        self.fraction = max(self.fraction, min(value, 1.0))

    def feed(self, line):
        line = line.rstrip("\n")
        m = re.match(r"^\s*==== (.*) ====\s*$", line)
        if m:
            head = m.group(1)
            names = [s for s, _ in STAGES]
            if head in names:
                i = names.index(head)
                width = (DESKTOP_END - DESKTOP_START) / len(STAGES)
                start = DESKTOP_START + i * width
                self._stage, self._span = head, (start, start + width)
                self.title = STAGES[i][1]
                self.detail = ""
                self._set(start)
                return
            for key, frac, words in INSTALL_STEPS:
                if head.startswith(key):
                    self._stage, self._span = None, (frac, frac)
                    self.title, self.detail = words, ""
                    self._set(frac)
                    return
            return
        # pkg: "[12/345] Installing foo-1.0..." -> progress inside a stage
        m = re.match(r"^\s*\[(\d+)/(\d+)\] (Fetching|Installing|Upgrading|Extracting) (\S+)", line)
        if m and self._stage:
            n, total = int(m.group(1)), int(m.group(2))
            a, b = self._span
            # fetching is the first half of a pkg run, installing the second
            part = n / max(total, 1) / 2
            if m.group(3) != "Fetching":
                part += 0.5
            self._set(a + (b - a) * part)
            self.detail = "%s %s" % (m.group(3), re.sub(r"\.\.\.$", "", m.group(4)))
            return
        m = re.match(r"^\s*-> (downloading|unpacking) (base|kernel|lib32)\.txz", line)
        if m:
            parts = ["base", "kernel", "lib32"]
            k = parts.index(m.group(2)) * 2 + (1 if m.group(1) == "unpacking" else 0)
            self._set(0.04 + 0.14 * (k + 1) / 6)
            self.detail = "%s %s" % (m.group(1).capitalize(), m.group(2))
            return
        if "applying security patches" in line:
            self._set(0.185)
            self.detail = "Applying security patches"
            return
        m = re.match(r"^\s*-> (.*)$", line)
        if m:
            self.detail = m.group(1)[:120]


# ----------------------------------------------------------- the install run ---
# install.sh runs apart from this program (doas daemon -f), keeps a state
# directory and is followed from there. The protocol is documented in
# lunabsd-setup (install.sh) and in CLAUDE.md here:
#
#   status   key=value: run, pid, state (running stopping done failed stopped),
#            mode, disk, exit, cleanup (complete partial erased none), left
#   out      everything install.sh prints, appended
#   result   the final message of a finished installation
#   refused.NONCE   one line: why this start was refused (another run holds the lock)

STATE_DIR_DEFAULT = "/var/run/luna-install"
START_WAIT_S = 10          # how long a start may take to show up in the state directory


def state_dir():
    """Where install.sh keeps the run (FBS_STATE_DIR: tests). Read when used.
    doas may hand install.sh a clean environment (the live system's doas.conf has
    keepenv, but nothing here relies on it): its default must be this one."""
    return os.environ.get("FBS_STATE_DIR") or STATE_DIR_DEFAULT


def _read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def parse_status(text):
    """The status file (key=value lines) -> dict of text."""
    out = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and re.fullmatch(r"[a-z_]+", key):
            out[key] = value.strip()
    return out


def status_pid(status):
    pid = status.get("pid", "")
    return int(pid) if pid.isdigit() else 0


def pid_alive(pid):
    """Does this process exist? install.sh runs as root: PermissionError means
    that it does. A pid that is not known (0) counts as alive: nothing is said
    about a program that cannot be looked at."""
    if pid <= 0:
        return True
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False          # (a number no process can have: a damaged status file)
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def tail_lines(path, count, max_bytes=1 << 20):
    """The last `count` lines of a text file ([] when it cannot be read)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]           # (the first one is cut)
    return lines[-count:] if count else lines


def read_status(path=None):
    """The status file of the run in this state directory ({} when there is none)."""
    return parse_status(_read_text(os.path.join(path or state_dir(), "status")))


class OutFollower:
    """Follows a file that grows (install.sh's `out`): each call gives the
    complete lines that came since the last one. It works on bytes and splits
    on newlines only: a line, or a multi-byte character, that a read cut in
    two is whole at the next read. final=True also gives an unfinished last
    line (when the run has ended)."""

    def __init__(self, path):
        self.path, self.offset, self.buf = path, 0, b""

    def read(self, final=False):
        try:
            size = os.path.getsize(self.path)
            if size < self.offset:        # replaced by a newer run: from the start
                self.offset, self.buf = 0, b""
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                data = f.read()
        except OSError:
            data = b""
        self.offset += len(data)
        self.buf += data
        parts = self.buf.split(b"\n")
        self.buf = parts.pop()
        if final and self.buf:
            parts.append(self.buf)
            self.buf = b""
        # a carriage return (a progress bar redrawing itself) leaves its last state
        return [p.decode("utf-8", "replace").rstrip("\r").rsplit("\r", 1)[-1] for p in parts]


class RunDir:
    """An install.sh run, seen from its state directory. (demo.DemoRun has the
    same methods: one way of following a run serves the demo and the real thing.)"""

    def __init__(self, path=None, log_file=""):
        self.path = path or state_dir()
        self.log_file = log_file
        self._out = OutFollower(os.path.join(self.path, "out"))

    def status(self):
        return read_status(self.path)

    def new_lines(self, final=False):
        return self._out.read(final)

    def result(self):
        return _read_text(os.path.join(self.path, "result")).strip()

    def refused(self, nonce):
        """Why this start was refused, or ""."""
        text = _read_text(os.path.join(self.path, "refused." + nonce))
        return text.strip().splitlines()[0] if text.strip() else ""

    def alive(self, pid):
        return pid_alive(pid)

    def log_lines(self, count):
        return tail_lines(self.log_file, count) if self.log_file else []


def parse_run_state(text):
    """The one line of `install.sh --status`: {"kind": idle|busy|ended|crashed, ...}.
    An install.sh without --status says "unknown option": idle."""
    for line in text.splitlines():
        f = line.rstrip("\r").split("\t")
        if f[0] == "idle":
            return {"kind": "idle"}
        if f[0] == "busy" and len(f) >= 3:
            return {"kind": "busy", "pid": int(f[1]) if f[1].isdigit() else 0, "run": f[2]}
        if f[0] == "ended" and len(f) >= 4:
            return {"kind": "ended", "run": f[1], "state": f[2], "exit": int(f[3]) if f[3].lstrip("-").isdigit() else None}
        if f[0] == "crashed" and len(f) >= 2:
            return {"kind": "crashed", "run": f[1]}
    return {"kind": "idle"}


def launch_command(install_sh, conf, nonce, prefix=("doas",), daemon=True):
    """The command that starts the installation, apart from this program:
    doas daemon -f env NO_COLOR=1 sh install.sh --config FILE --yes
    --consume-config --run-id NONCE. daemon(8) is FreeBSD's; tests (daemon=False)
    start the same install.sh in the background with sh. prefix: ("doas",), or
    () when this runs as root."""
    run = ["/usr/bin/env", "NO_COLOR=1", "/bin/sh", install_sh, "--config", conf, "--yes",
           "--consume-config", "--run-id", nonce]
    if daemon:
        return list(prefix) + ["/usr/sbin/daemon", "-f"] + run
    return list(prefix) + ["/bin/sh", "-c", '"$@" </dev/null >/dev/null 2>&1 &', "sh"] + run


def parse_cleanup(text):
    """The lines of `install.sh --cleanup DISK` -> [{kind: removed|kept, text}]
    in words."""
    out = []
    for line in text.splitlines():
        f = line.rstrip("\r").split("\t")
        if f[0] == "removed" and len(f) >= 2:
            size = int(f[2]) if len(f) > 2 and f[2].isdigit() else 0
            gb = " (%d GB)" % max(1, round(size / 1073741824)) if size else ""
            out.append({"kind": "removed", "text": "Removed %s%s." % (f[1], gb)})
        elif f[0] == "kept" and len(f) >= 2:
            why = f[2] if len(f) > 2 and f[2] else "it is not an unfinished installation"
            out.append({"kind": "kept", "text": "Kept %s: %s." % (f[1], why.rstrip("."))})
    return out


def last_error(lines):
    """The last "ERROR: ..." line install.sh printed, without the word, or ""."""
    for line in reversed(lines):
        m = re.match(r"^\s*(?:ERROR|FATAL)\b:?\s*(.*\S)", line)
        if m:
            return m.group(1)
    return ""


def cleanup_wording(cleanup, mode="", left=""):
    """What the last page says about the disk after an installation that did
    not finish; cleanup is the status file's cleanup= ("" when it is not known:
    the program was killed)."""
    if cleanup == "complete":
        return "Nothing is lost: the partitions the installer had made were removed."
    if cleanup == "partial":
        what = " (%s)" % left.replace(" ", ", ") if left else ""
        return ("Some of the partitions the installer had made could not be removed%s. "
                "Back to the disk shows what is left and offers to remove it." % what)
    if cleanup == "erased":
        return "The disk was erased, as you chose; install again to use it."
    if cleanup == "none":
        return "Nothing was changed on the disk."
    if mode == "erase":
        return "The installation stopped when the disk may already have been erased, as you chose; install again to use it."
    return ("The installation stopped without saying what it left on the disk. Back to the disk "
            "checks it and offers to remove what is left.")


def stop_wording(mode):
    """The "Stop the installation?" question's explanation, by the way of installing."""
    if mode == "erase":
        return "Stopping cancels the installation. The disk stays erased; you would have to install again to use it."
    if mode == "alongside":
        return "Stopping cancels the installation. The partitions it made are removed; your other systems are not touched."
    return "Stopping cancels the installation; to use it, you would have to start it again."


def end_cause(state, exit_code, lines):
    """Why the run did not finish, in a sentence or two. state: stopped, failed,
    crashed (no longer running without saying it ended), notstarted; lines: what
    it printed."""
    if state == "stopped":
        return "You stopped the installation."
    if state == "crashed":
        return ("The installation program is no longer running, and it did not say that it had finished: "
                "the computer was turned off, or the program was stopped from outside.")
    if state == "notstarted":
        return "The installation did not start: the installation program did not answer within %d seconds." % START_WAIT_S
    err = last_error(lines)
    if err:
        return "The installation stopped with an error: %s" % err
    quiet = not any(l.strip() for l in lines)
    code = " (exit code %d)" % exit_code if exit_code is not None else ""
    return "The installation program stopped%s%s." % (code, " without saying why" if quiet else "")
