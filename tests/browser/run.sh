#!/bin/sh
# Check the dashboard in a real browser, against a real Home Assistant and simulated units.
#
#   sh tests/browser/run.sh                     every state and every control
#   sh tests/browser/run.sh --subset            normal, alarm and unreachable only
#   sh tests/browser/run.sh --screenshots DIR   write the pictures for the README instead
#
# Needs only Podman. VERSION is the Home Assistant version. FAILURES is a folder for pictures
# of failed checks. On Windows, run it inside the Podman machine, from the repository root:
#   wsl -d podman-machine-default sh tests/browser/run.sh
#
# The containers share a network without any interface but loopback, so nothing can leave it.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
component=$(cd "$here/../../custom_components/nilan_modbus" && pwd)
image=ghcr.io/home-assistant/home-assistant:${VERSION:-2026.12.3}
browser=localhost/nilan-browser:1
name=nilan-browser-$$

mode=full
script=checks.mjs
out=${FAILURES:-}
case ${1:-} in
  '') ;;
  --subset) mode=subset ;;
  --screenshots) script=screenshots.mjs; out=${2:?Give a folder for the pictures} ;;
  *) sed -n '2,14s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac

finish() {
  result=$?
  [ $result -eq 0 ] || podman logs "$name" 2>&1 | tail -n 40 || :
  podman rm --force --time 5 "$name" >/dev/null 2>&1 || :
  podman volume rm --force "$name" >/dev/null 2>&1 || :
  exit $result
}
trap finish EXIT
trap 'exit 130' INT TERM

podman build --quiet --tag "$browser" "$here" >/dev/null
# A named volume, because the checks change the installed integration and restart.
podman volume create "$name" >/dev/null
podman run --detach --name "$name" --network none --volume "$name:/config" \
  --volume "$here:/checks:ro" --volume "$component:/component:ro" --entrypoint sh "$image" -c '
    mkdir -p /config/custom_components
    cp -r /component /config/custom_components/nilan_modbus
    cp /checks/config/* /config
    while python -B /checks/start.py --config /config; [ $? -eq 100 ]; do :; done' >/dev/null

if [ -n "$out" ]; then
  mkdir -p "$out"
  set -- --volume "$(cd "$out" && pwd):/out"
else
  set --
fi
podman run --rm --network "container:$name" --shm-size 1g --volume "$name:/config" \
  --volume "$here:/checks/src:ro" --env "MODE=$mode" "$@" "$browser" node --test-reporter spec "src/$script"
