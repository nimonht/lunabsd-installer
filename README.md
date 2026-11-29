# lunabsd-installer

LunaBSD's graphical installer (PyQt6 + QML), on the live ISO. It asks the
questions and shows the progress; the work is done by `install.sh` of
[lunabsd-setup](https://github.com/nimonht/lunabsd-setup) (`install.sh --probe`
for the facts, `install.sh --config FILE --yes` to install).

| Path | What |
|---|---|
| `luna-installer` | the program |
| `luna_installer/backend.py` | the logic, plain Python (tested anywhere) |
| `luna_installer/app.py` | the Qt glue |
| `qml/` | the pages and the design system (Qt's Basic style; colours and fonts at the top of `Main.qml`) |
| `luna-wifi` | the Wi-Fi helper (root) |
| `tests/installer-test.py` | the logic tests |

It is the `installer/` of the LunaBSD tree (lunabsd-setup's `tools/compose.sh`).
To run it from a checkout, give it a tree:

```sh
git clone https://github.com/nimonht/lunabsd-setup
git clone https://github.com/nimonht/lunabsd-installer
python3 lunabsd-installer/tests/installer-test.py                 # finds ../lunabsd-setup
python3 lunabsd-installer/tests/behaviour-test.py                 # the real window, off screen, against a stand-in install.sh
sh lunabsd-setup/tools/compose.sh /tmp/tree                       # a whole tree, with this checkout
python3 /tmp/tree/installer/luna-installer --demo                 # click through it (nothing is changed)
LUNA_DEMO=nodisk python3 /tmp/tree/installer/luna-installer --demo   # other made-up situations: nodisk, nonus-encrypt, mok, fail, stop, offline, slow-probe, stale
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software \
  python3 /tmp/tree/installer/luna-installer --screenshots /tmp/shots   # every page and situation; fails on QML warnings
```

License: BSD 2-Clause.
