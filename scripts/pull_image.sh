#!/usr/bin/env bash
# Pulls a container image, retrying when the registry is briefly down (Docker Hub
# sometimes answers 504). Used by build_package.sh and smoke_test.sh.
#
#   scripts/pull_image.sh <engine> <image>
set -euo pipefail

[[ $# -eq 2 ]] || {
    echo "Usage: $0 <engine> <image>" >&2
    exit 2
}
engine=$1
image=$2

for attempt in 1 2 3 4 5; do
    "$engine" pull "$image" && exit 0
    [[ $attempt -lt 5 ]] || break
    echo "Pulling $image failed (attempt $attempt of 5); retrying in $((attempt * 20)) s" >&2
    sleep $((attempt * 20))
done
echo "Could not pull $image" >&2
exit 1
