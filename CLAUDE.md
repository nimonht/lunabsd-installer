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
  step by the tests: the `--probe` line format, the answers file
  (`ANSWER_KEYS` = the variables install.sh reads), the progress lines
  (`==== title ====`), the stage list, the `WIZ_LANGS`/`WIZ_LAYOUTS` tables
  in lib/wizard.sh, and `/var/run/luna-live/{session,reason}` (lunabsd-iso).
- User-facing text is for non-experts: plain words, say what to do next.

```sh
python3 tests/installer-test.py   # needs ../lunabsd-setup (or LUNABSD_TREE)
sh tests/luna-wifi-test.sh        # luna-wifi connect vs a stand-in wpa_supplicant (needs ../lunabsd-setup or FBS_LIB)
```
