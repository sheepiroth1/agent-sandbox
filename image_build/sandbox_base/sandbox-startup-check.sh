#!/bin/sh
# Checks the startup scripts of a sandbox image (/etc/sandbox/startup_scripts.d).
#
#   sandbox-startup-check base|harness|project   at build time, in each layer's
#                                                Containerfile, after copying its
#                                                scripts in
#   sandbox-startup-check --verify               at start (sandbox-entrypoint)
#
# Each image layer adds its scripts to startup_scripts.d/root/ (run as root)
# and startup_scripts.d/user/ (run as the host user), named NNN-<name>:
#   base     000-099      harness  100-199      project  200-299
# Scripts run in name order. The check fails (and the build or the start stops) on:
#   - a name that is not NNN-<letters, digits, . _ ->
#   - two scripts in the same folder with the same number
#   - a number outside the layer's range (build) or outside every range
#   - a script that is not a root-owned executable file, writable only by root
#   - a script of a lower layer changed or removed by a later layer (build)
#   - at start: any script added, changed or removed since the build
# .manifest records, per script, the layer that added it and its sha256; it is
# written at build time only. The image's files belong to root and the harness
# runs as the host user, so nothing here can change at run time; --verify
# checks it anyway.
set -eu

D=/etc/sandbox/startup_scripts.d
M=$D/.manifest
err=0

fail() { echo "[sandbox-startup-check] ERROR: $*" >&2; err=1; }

range() {   # layer -> "low high"
  case $1 in
    base) echo "0 99" ;;
    harness) echo "100 199" ;;
    project) echo "200 299" ;;
    *) return 1 ;;
  esac
}

mode=${1:-}
if [ "$mode" != --verify ]; then
  range "$mode" >/dev/null || { echo "usage: sandbox-startup-check base|harness|project|--verify" >&2; exit 2; }
fi

mkdir -p "$D/root" "$D/user"
[ -f "$M" ] || : > "$M"

# Every script now: "<folder>/<name> <sha256>".
current=$(
  for dir in root user; do
    for f in "$D/$dir"/* "$D/$dir"/.[!.]* "$D/$dir"/..?*; do
      [ -e "$f" ] || [ -L "$f" ] || continue
      name=${f##*/}
      case $name in .gitkeep) continue ;; esac
      echo "$dir/$name $( [ -f "$f" ] && sha256sum "$f" | cut -d' ' -f1 || echo -)"
    done
  done
)

# Checks of every script.
seen=""
for dir in root user; do
  [ "$(stat -c %u "$D/$dir")" = 0 ] && [ -z "$(find "$D/$dir" -maxdepth 0 -perm /022)" ] \
    || fail "$D/$dir must belong to root and be writable only by root"
done
echo "$current" | { while read -r rel _sum; do
  [ -n "$rel" ] || continue
  f=$D/$rel
  name=${rel#*/}
  dir=${rel%%/*}
  if ! echo "$name" | grep -Eq '^[0-9]{3}-[A-Za-z0-9._-]+$'; then
    fail "$f: name must be NNN-<name> (3 digits, then letters, digits, . _ -)"; continue
  fi
  num=$(echo "$name" | cut -c1-3)
  [ "$(expr "$num" + 0)" -le 299 ] || fail "$f: number $num is outside every layer (000-299)"
  if [ -L "$f" ] || [ ! -f "$f" ] || [ ! -x "$f" ]; then
    fail "$f: must be an executable file (not a link or folder)"
  elif [ "$(stat -c %u "$f")" != 0 ] || [ -n "$(find "$f" -perm /022)" ]; then
    fail "$f: must belong to root and be writable only by root"
  fi
  dup=$(echo "$current" | grep -c "^$dir/$num-" || true)
  [ "$dup" -le 1 ] || fail "$f: $dup scripts in $D/$dir have the number $num"
done; exit $err; } || err=1
[ $err = 0 ] || exit 1

if [ "$mode" = --verify ]; then
  # Exactly the scripts of the build, unchanged.
  recorded=$(cut -d' ' -f2,3 "$M" | sort)
  now=$(echo "$current" | grep -v '^$' | sort || true)
  if [ "$recorded" != "$now" ]; then
    fail "startup scripts differ from the build (.manifest):"
    printf '%s\n' "$recorded" > /tmp/.ssc-a.$$; printf '%s\n' "$now" > /tmp/.ssc-b.$$
    diff /tmp/.ssc-a.$$ /tmp/.ssc-b.$$ | grep '^[<>]' | sed 's/^</  built:/; s/^>/  now:  /' >&2 || true
    rm -f /tmp/.ssc-a.$$ /tmp/.ssc-b.$$
  fi
  exit $err
fi

# Build: the lower layers' scripts must be unchanged; the new ones in range.
set -- $(range "$mode")
low=$1 high=$2
while read -r layer rel sum; do
  [ -n "$rel" ] || continue
  now=$(echo "$current" | awk -v r="$rel" '$1 == r {print $2}')
  if [ -z "$now" ]; then
    fail "$D/$rel (added by the $layer layer) was removed"
  elif [ "$now" != "$sum" ]; then
    fail "$D/$rel (added by the $layer layer) was changed"
  fi
done < "$M"
new=""
for line in $(echo "$current" | tr ' ' '|'); do
  rel=${line%%|*} sum=${line#*|}
  awk -v r="$rel" '$2 == r {found=1} END {exit !found}' "$M" && continue
  num=$(echo "${rel#*/}" | cut -c1-3)
  case $num in [0-9][0-9][0-9]) ;; *) continue ;; esac
  n=$(expr "$num" + 0)
  if [ "$n" -lt "$low" ] || [ "$n" -gt "$high" ]; then
    fail "$D/$rel: the $mode layer uses $(printf %03d "$low")-$(printf %03d "$high"), not $num"
  fi
  new="$new$mode $rel $sum
"
done
[ $err = 0 ] || exit 1
printf '%s' "$new" >> "$M"
chmod 644 "$M"
echo "[sandbox-startup-check] $mode layer: OK ($(printf '%s' "$new" | grep -c . || true) new scripts)"
