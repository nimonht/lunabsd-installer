#!/bin/sh
# tests/luna-wifi-test.sh - "luna-wifi connect" against a stand-in
# wpa_supplicant (wpa_cli) that applies WPA's rules: the password reaches it
# exactly as typed, open networks need none, and what goes wrong is said in
# plain words. Runs anywhere with a POSIX sh (CI, FreeBSD's /bin/sh).
# Needs lib/wifi.sh: FBS_LIB, or lunabsd-setup checked out next to this.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
FBS_LIB=${FBS_LIB:-$HERE/../../lunabsd-setup/lib}
[ -r "$FBS_LIB/wifi.sh" ] || { echo "luna-wifi-test: no lib/wifi.sh (set FBS_LIB)" >&2; exit 1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
export FBS_LIB T LUNA_WIFI_CONF="$T/wpa_supplicant.conf" LUNA_WIFI_CARRY="$T/carry"
PATH="$T/bin:$PATH"

# stand-ins: wpa_cli keeps its state in $T; the rest do nothing
for c in sleep dhclient sysrc service; do printf '#!/bin/sh\nexit 0\n' > "$T/bin/$c"; done
printf '#!/bin/sh\n[ "${1:-}" = -l ] && echo "lo0 wlan0"\nexit 0\n' > "$T/bin/ifconfig"
printf '#!/bin/sh\necho iwlwifi0\n' > "$T/bin/sysctl"
cat > "$T/bin/wpa_cli" <<'EOF'
#!/bin/sh
shift 2    # -i wlan0
cmd=$1; shift
case "$cmd" in
ping) echo PONG ;;
scan_results) printf 'bssid / frequency / signal level / flags / ssid\n'; cat "$T/scan" ;;
list_networks) printf 'network id / ssid / bssid / flags\n' ;;
add_network) echo 0 ;;
set_network)
	echo "set $2 $3" >> "$T/calls"
	case "$2" in
	psk)	# wpa_supplicant's rule: a quoted passphrase of 8-63 bytes, or 64 hex digits
		v=$3
		case "$v" in
		\"*\") v=${v#\"}; v=${v%\"}; n=$(printf '%s' "$v" | wc -c)
			[ "$n" -ge 8 ] && [ "$n" -le 63 ] && echo OK || echo FAIL ;;
		*) [ ${#v} -eq 64 ] && echo OK || echo FAIL ;;
		esac ;;
	*) echo OK ;;
	esac ;;
status) cat "$T/state" 2>/dev/null ;;
*) echo "$cmd" >> "$T/calls"; echo OK ;;
esac
EOF
chmod +x "$T/bin"/*

TAB=$(printf '\t')
net() { printf '00:00:00:00:00:0%s\t2412\t-50\t%s\t%s\n' "$1" "$2" "$3"; }
{ net 1 '[WPA2-PSK-CCMP][ESS]' 'Home Net'; net 2 '[ESS]' 'Cafe'; net 3 '[WEP][ESS]' 'Old'
  net 4 '[RSN-SAE-CCMP][ESS]' '\xc3\xa0 la maison'; } > "$T/scan"

pass=0 fail=0
# try NAME SSID PASSWORD STATE WANT-EXIT WANT-CALL [WANT-MESSAGE]
try() {
	: > "$T/calls"; printf 'wpa_state=%s\n' "$4" > "$T/state"
	out=$(printf '%s\n' "$3" | sh "$HERE/../luna-wifi" connect "$2" 2>&1); rc=$?
	if [ "$rc" = "$5" ] && grep -qxF -- "$6" "$T/calls" && { [ -z "${7:-}" ] || printf '%s' "$out" | grep -qF -- "$7"; }; then
		pass=$((pass + 1))
	else
		fail=$((fail + 1)); echo "FAIL $1: exit $rc (want $5), output: $out"; sed 's/^/   call: /' "$T/calls"
	fi
}

try "a WPA password, as typed" "Home Net" 'secret12' COMPLETED 0 'set psk "secret12"'
try "spaces, quotes, \$, backslash, backquote: all kept" "Home Net" 'pa ss"w$\d`x' COMPLETED 0 'set psk "pa ss"w$\d`x"'
try "Vietnamese letters are kept" "Home Net" 'Gr\xc3\xbc\xc3\x9fe-123' COMPLETED 0 'set psk "Gr\xc3\xbc\xc3\x9fe-123"'
try "64 hex digits: the key itself" "Home Net" "$(printf '%064d' 7)" COMPLETED 0 "set psk $(printf '%064d' 7)"
try "the connection is saved" "Home Net" 'secret12' COMPLETED 0 save_config
try "an open network: no password" "Cafe" '' COMPLETED 0 'set key_mgmt NONE'
try "WPA3 (SAE) takes the password too" "à la maison" 'secret12' COMPLETED 0 'set psk "secret12"'
try "WEP: the key" "Old" 'abcde' COMPLETED 0 'set wep_key0 "abcde"'
try "7 characters: wpa_supplicant says no, we say why" "Home Net" '1234567' COMPLETED 1 remove_network "8 to 63 characters"
try "a wrong password: said so, and forgotten" "Home Net" 'wrongpass' 4WAY_HANDSHAKE 1 remove_network "was not accepted"
try "out of range: said so" "Home Net" 'secret12' SCANNING 1 remove_network "come closer"
# (an empty password on a secured network: luna-wifi stops before wpa_cli)
: > "$T/calls"; out=$(printf '\n' | sh "$HERE/../luna-wifi" connect "Home Net" 2>&1); rc=$?
if [ "$rc" = 1 ] && [ ! -s "$T/calls" ] && printf '%s' "$out" | grep -qF "a password is needed for Home Net"; then
	pass=$((pass + 1)); else fail=$((fail + 1)); echo "FAIL an empty password on a secured network: exit $rc, $out"; fi
# a failed attempt is never saved
try "a failed attempt is not saved" "Home Net" '1234567' COMPLETED 1 enable_network
grep -qx save_config "$T/calls" && { fail=$((fail + 1)); echo "FAIL a failed attempt was saved"; }

echo "luna-wifi-test: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
