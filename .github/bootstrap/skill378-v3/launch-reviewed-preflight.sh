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
# Fixed OS trust anchors: stat/readlink are themselves checked below. No
# candidate bytes are processed until the whole resolver has passed.
# Walk each component (including symlinks) without canonicalizing away
# unchecked ancestors. Symlink modes are not permissions on Linux; check UID.
protected_chain() {
  local pending="$1" name="$2" core="$3" path=/ part item owner mode link hops=0 applet=0
  while [[ -n "$pending" ]]; do
    part="${pending%%/*}"
    if [[ "$pending" == */* ]]; then pending="${pending#*/}"; else pending=; fi
    case "$part" in ""|.) continue ;; ..) path="${path%/*}"; path="${path:-/}"; continue ;; esac
    item="${path%/}/$part"
    owner="$(/usr/bin/stat -c %u -- "$item" 2>/dev/null)" || return 1
    [[ "$owner" = 0 ]] || return 2
    if [[ -L "$item" ]]; then
      (( ++hops <= 40 )) || return 3
      case "$item" in
        /bin|/sbin|/usr/bin/"$name"|/usr/sbin/"$name"|/bin/"$name"|/sbin/"$name") ;;
        /usr/lib/cargo/bin/coreutils/"$name") [[ "$core" = yes ]] || return 3; applet=1 ;;
        *) return 3 ;;
      esac
      link="$(/usr/bin/readlink -- "$item" 2>/dev/null)" || return 1
      [[ -n "$link" ]] || return 3
      [[ "$link" != /* ]] || path=/
      pending="$link${pending:+/$pending}"
      continue
    fi
    mode="$(/usr/bin/stat -c %a -- "$item" 2>/dev/null)" || return 1
    [[ "$mode" =~ ^[0-7]+$ ]] && (( (8#$mode & 8#022) == 0 )) || return 2
    [[ -z "$pending" || -d "$item" ]] || return 3
    path="$item"
  done
  [[ -f "$path" && -x "$path" ]] || return 1
  case "$path" in
    /usr/bin/"$name"|/usr/sbin/"$name"|/bin/"$name"|/sbin/"$name") ;;
    /usr/bin/gnu"$name"|/usr/sbin/gnu"$name"|/usr/lib/cargo/bin/coreutils/"$name")
      [[ "$core" = yes ]] || return 3 ;;
    /usr/bin/coreutils)
      [[ "$core" = yes && "$applet" = 1 ]] || return 3 ;;
    *) return 3 ;;
  esac
}
# Root itself is an ancestor too.
[[ "$(/usr/bin/stat -c %u -- / 2>/dev/null)" = 0 ]] || fail 'protected launcher tool root ownership'
root_mode="$(/usr/bin/stat -c %a -- / 2>/dev/null)"
[[ "$root_mode" =~ ^[0-7]+$ ]] && (( (8#$root_mode & 8#022) == 0 )) || fail 'protected launcher tool root mode'
for tool in readlink stat mktemp cat chmod sha256sum dirname timeout rm env; do
  reason=0
  protected_chain "/usr/bin/$tool" "$tool" yes || reason=$?
  if (( reason != 0 )); then
    # Only fixed tool identities and finite classification, never a host path.
    printf 'BLOCK: launcher auxiliary %s check %s\n' "$tool" "$reason" >&2
    fail 'protected launcher tool chain rejected'
  fi
done
# Fixed system executable only, no PATH discovery/toolcache fallback.
[[ "$3" = /usr/bin/python3.12 ]] || fail 'Python runtime selection outside fixed system path'
protected_regular() {
  local item="$1" owner mode
  [[ -f "$item" && ! -L "$item" ]] || return 1
  while :; do
    [[ ! -L "$item" ]] || return 1
    owner="$(/usr/bin/stat -c %u -- "$item" 2>/dev/null)" || return 1
    mode="$(/usr/bin/stat -c %a -- "$item" 2>/dev/null)" || return 1
    [[ "$owner" = 0 && "$mode" =~ ^[0-7]+$ ]] && (( (8#$mode & 8#022) == 0 )) || return 2
    [[ "$item" = / ]] && break
    item="${item%/*}"; item="${item:-/}"
    [[ -d "$item" ]] || return 1
  done
}
protected_regular /usr/lib/os-release || fail 'runtime OS identity not protected'
os_id= os_version=
while IFS= read -r line; do
  case "$line" in ID=*) os_id="$line" ;; VERSION_ID=*) os_version="$line" ;; esac
done < /usr/lib/os-release
[[ "$os_id" = ID=ubuntu && "$os_version" = 'VERSION_ID="24.04"' ]] || fail 'runtime OS not Ubuntu 24.04'
protected_regular /usr/bin/python3.12 && [[ -x /usr/bin/python3.12 ]] || fail 'Python runtime regular chain not protected'
protected_regular /usr/bin/dpkg-query && [[ -x /usr/bin/dpkg-query ]] || fail 'Python package-query executable not protected'
protected_regular /var/lib/dpkg/status || fail 'Python package status not protected'
# Debian/Ubuntu dpkg may store a native package list with the arch suffix.
# Validate its protected metadata path before querying package ownership/status.
list_ok=no
for list in /var/lib/dpkg/info/python3.12-minimal.list /var/lib/dpkg/info/python3.12-minimal:amd64.list; do
  if [[ -e "$list" || -L "$list" ]]; then
    protected_regular "$list" || fail 'Python package file list not protected'
    list_ok=yes
  fi
done
[[ "$list_ok" = yes ]] || fail 'Python package file list unavailable'
# Require the exact package association, including the permitted native amd64
# qualification. Read only protected package metadata, with no network.
owner="$(/usr/bin/timeout --kill-after=1 5 /usr/bin/dpkg-query --admindir=/var/lib/dpkg -S /usr/bin/python3.12 2>/dev/null)" || fail 'Python package owner unavailable'
case "$owner" in
  'python3.12-minimal: /usr/bin/python3.12') package=python3.12-minimal ;;
  'python3.12-minimal:amd64: /usr/bin/python3.12') package=python3.12-minimal:amd64 ;;
  *) fail 'Python package owner differs' ;;
esac
status="$(/usr/bin/timeout --kill-after=1 5 /usr/bin/dpkg-query --admindir=/var/lib/dpkg -W -f='${Status}' "$package" 2>/dev/null)" || fail 'Python package status unavailable'
[[ "$status" = 'install ok installed' ]] || fail 'Python package not fully installed'
python=/usr/bin/python3.12
# Measure the exact protected interpreter only after OS/package/chain checks.
# The fixed program emits only a three-component version; raw stdout/stderr
# is never echoed and a malformed value blocks before staging.
version="$(/usr/bin/timeout --kill-after=1 5 /usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin LANG=C HOME=/nonexistent \
  "$python" -I -S -B -c 'import sys; v=sys.version_info; sys.exit(2) if not (sys.platform == "linux" and sys.implementation.name == "cpython" and v[:2] == (3, 12) and sys.executable == "/usr/bin/python3.12") else print(f"{v.major}.{v.minor}.{v.micro}")' 2>/dev/null)" ||
  fail 'Python runtime version or identity differs'
[[ "$version" =~ ^3\.12\.(0|[1-9][0-9]{0,2})$ ]] || fail 'Python runtime version format differs'
printf 'SYNTHETIC_SYSTEM_CPYTHON_VERSION=%s\n' "$version"
# Invocation remains /usr/bin/<applet>, never resolved multicall target.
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
# The external trusted caller verifies launcher bytes and source SHA before invoking this launcher.
# Fixed protected B for this V5 proposal only. Never accept H as authority.
exec_status=0
/usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin LANG=C HOME=/nonexistent "$python" -I -S -B "$temp/preflight.py" \
  --trusted-checkout "$4" --authority-sha 6e356d38516e2c7ef603ad9f657bff9ad68031bf \
  --expected-script-sha256 "$2" --execute-synthetic-only || exec_status=$?
exit "$exec_status"
