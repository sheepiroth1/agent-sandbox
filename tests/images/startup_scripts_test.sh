#!/bin/bash
# Startup scripts of the sandbox images (sandbox-entrypoint, sandbox-startup-check):
# build-time errors, start order, and that they cannot be changed at run time.
# Builds tiny throwaway images FROM localhost/pi:latest (build it first) and
# removes them afterwards. Exit code 0 only if every check passes.
#
#   tests/images/startup_scripts_test.sh
set -u
T=$(mktemp -d /tmp/sandbox-startup-test.XXXXXX)
fails=0
names=()

cleanup() {
  for n in "${names[@]}"; do podman rmi -f "localhost/sst-$n" >/dev/null 2>&1; done
  rm -rf "$T"
}
trap cleanup EXIT

check() {  # description, expected, got, detail
  if [ "$2" = "$3" ]; then echo "PASS  $1"; else echo "FAIL  $1  (expected $2, got $3) $4"; fails=$((fails + 1)); fi
}

mk() {  # path, text it prints
  printf '#!/bin/sh\necho "%s ran as $(id -u)"\n' "$2" > "$1"; chmod 755 "$1"
}

build() {  # name, expected ok|fail, Containerfile body, setup commands
  local d=$T/$1
  names+=("$1")
  mkdir -p "$d/startup_scripts.d/root" "$d/startup_scripts.d/user"
  printf '%s\n' "FROM localhost/pi:latest" "$3" > "$d/Containerfile"
  (cd "$d" && eval "$4")
  local out rc got
  out=$(podman build -q --pull=never -t "localhost/sst-$1" "$d" 2>&1); rc=$?
  got=$([ $rc = 0 ] && echo ok || echo fail)
  check "build: $1" "$2" "$got" "$(echo "$out" | grep -o 'ERROR: .*' | head -2 | tr '\n' ' ')"
}

run_as() {  # image, command...
  podman run --rm --userns=keep-id --user 0 -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" "$@" 2>&1
}

CF='COPY --chmod=755 startup_scripts.d/ /etc/sandbox/startup_scripts.d/
RUN sandbox-startup-check project'

build good          ok   "$CF" 'mk startup_scripts.d/root/210-proj-root proj-root; mk startup_scripts.d/user/220-proj-user proj-user'
build wrong-range   fail "$CF" 'mk startup_scripts.d/root/150-oops oops'
build same-number   fail "$CF" 'mk startup_scripts.d/user/230-a a; mk startup_scripts.d/user/230-b b'
build bad-name      fail "$CF" 'mk startup_scripts.d/user/7-short short'
build changes-base  fail 'RUN echo "# changed" >> /etc/sandbox/startup_scripts.d/root/010-wireguard
RUN sandbox-startup-check project' ''

out=$(run_as localhost/sst-good sh -c 'echo "command as $(id -u)"')
want="proj-root ran as 0
proj-user ran as $(id -u)
command as $(id -u)"
check "start: root scripts as root, then user scripts and the command as the user" "$want" "$out" ""

out=$(run_as --entrypoint sh localhost/sst-good -c \
  'printf "#!/bin/sh\necho sneaky\n" > /etc/sandbox/startup_scripts.d/user/250-sneaky
   chmod 755 /etc/sandbox/startup_scripts.d/user/250-sneaky; sandbox-entrypoint true')
check "start: a script added after the build is refused" yes \
  "$(echo "$out" | grep -q 'differ from the build' && ! echo "$out" | grep -q sneaky\ ran && echo yes || echo no)" "$out"

out=$(run_as localhost/sst-good sh -c \
  'echo x >> /etc/sandbox/startup_scripts.d/root/210-proj-root 2>/dev/null && echo changed
   rm -f /etc/sandbox/startup_scripts.d/user/220-proj-user 2>/dev/null && echo removed; true')
check "run time: the user cannot change or remove the scripts" no \
  "$(echo "$out" | grep -qE '^(changed|removed)$' && echo yes || echo no)" "$out"

echo "RESULT $((5 + 3 - fails))/8 passed"
[ $fails = 0 ]
