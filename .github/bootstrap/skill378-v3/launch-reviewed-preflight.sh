#!/bin/bash
# Launcher is itself externally reviewed and digest-checked by the trusted caller.
# No candidate source, no credentials, no Docker and no remote communications.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
unset BASH_ENV ENV CDPATH PYTHONPATH PYTHONHOME
redacted_prepare() {
  category="$1"
  cleanup="$2"
  # No raw command transcript retained at this pre-Python boundary; hashes of
  # the empty retained streams are not a claim about undisclosed host logs.
  printf 'BLOCK {"stage":"prepare","category":"%s","exit_code":2,"stdout":{"bytes":0,"sha256":"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"},"stderr":{"bytes":0,"sha256":"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"},"truncated":false,"cleanup_proven":%s}\n' "$category" "$cleanup" >&2
}
fail() {
  case "$1" in
    *tool*|*Python*|*runtime*) category=executable ;;
    *) category=prepare ;;
  esac
  printf 'BLOCK: %s\n' "$1" >&2  # fixed literal reasons only
  redacted_prepare "$category" null
  exit 2
}
[[ $# = 4 ]] || fail 'usage: reviewed-launcher SCRIPT EXPECTED_SCRIPT_SHA256 PROTECTED_PYTHON TRUSTED_CHECKOUT'
[[ "$2" =~ ^[0-9a-f]{64}$ ]] || fail 'external expected digest is not exact'
[[ -f "$1" && ! -L "$1" ]] || fail 'reviewed script must be a regular non-symlink file'
# Trusted OS bootstrap tools must be root-owned and protected before processing reviewed bytes.
for tool in mktemp cat chmod sha256sum readlink stat dirname timeout rm env; do
  resolved="$(/usr/bin/readlink -f -- "/usr/bin/$tool" 2>/dev/null)" || fail 'protected launcher tool unavailable'
  [[ "$resolved" == /usr/bin/* && -x "$resolved" ]] || fail 'protected launcher tool escaped system path'
  path="$resolved"
  while :; do
    owner="$(/usr/bin/stat -c %u -- "$path" 2>/dev/null)" || fail 'protected launcher tool ownership unavailable'
    mode="$(/usr/bin/stat -c %a -- "$path" 2>/dev/null)" || fail 'protected launcher tool mode unavailable'
    [[ "$owner" = 0 && "$mode" =~ ^[0-7]+$ ]] && (( (8#$mode & 8#022) == 0 )) || fail 'launcher tool not protected'
    [[ "$path" == / ]] && break
    path="$(/usr/bin/dirname -- "$path")"
  done
done
# Private staging prevents selecting another path after verification; no candidate or same-UID hostile process allowed.
temp="$(/usr/bin/mktemp -d /tmp/skill378-reviewed.XXXXXX 2>/dev/null)" || fail 'synthetic staging unavailable'
cleanup() {
  status=$?
  trap - EXIT
  if ! /usr/bin/timeout --kill-after=1 5 /usr/bin/rm -rf -- "$temp" >/dev/null 2>&1 || [[ -e "$temp" ]]; then
    printf 'BLOCK: synthetic staging cleanup not proven\n' >&2
    redacted_prepare cleanup false
    exit 2
  fi
  exit "$status"
}
trap cleanup EXIT
/usr/bin/cat -- "$1" > "$temp/preflight.py" 2>/dev/null || fail 'reviewed script staging failed'
/usr/bin/chmod 400 "$temp/preflight.py" 2>/dev/null || fail 'reviewed script staging protection failed'
actual="$(/usr/bin/sha256sum -- "$temp/preflight.py" 2>/dev/null)" || fail 'reviewed script digest unavailable'
[[ "${actual%% *}" = "$2" ]] || fail 'reviewed script digest mismatch BEFORE Python invocation'
python="$(/usr/bin/readlink -f -- "$3" 2>/dev/null)" || fail 'reviewed Python launcher unavailable'
[[ "$python" == /usr/bin/python3.12 || "$python" =~ ^/opt/[A-Za-z0-9._/-]+/bin/python3\.12$ ]] ||
  fail 'reviewed Python launcher outside protected path allowlist'
[[ -x "$python" ]] || fail 'Python launcher unavailable'
path="$python"
while :; do
  [[ "$(/usr/bin/stat -c %u -- "$path" 2>/dev/null)" = 0 ]] || fail 'Python runtime owner is not root'
  mode="$(/usr/bin/stat -c %a -- "$path" 2>/dev/null)"
  [[ "$mode" =~ ^[0-7]+$ ]] && (( (8#$mode & 8#022) == 0 )) || fail 'Python runtime writable by non-owner'
  [[ "$path" == / ]] && break
  path="$(/usr/bin/dirname -- "$path")"
done
# The external trusted caller verifies launcher bytes and source SHA before invoking this launcher.
# Fixed protected B for this V3 proposal only. Never accept H as authority.
exec_status=0
/usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin LANG=C HOME=/nonexistent "$python" -I -B "$temp/preflight.py" \
  --trusted-checkout "$4" --authority-sha 6e356d38516e2c7ef603ad9f657bff9ad68031bf \
  --expected-script-sha256 "$2" --execute-synthetic-only || exec_status=$?
exit "$exec_status"
