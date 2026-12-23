#!/bin/bash
# Test the phone app, build a new version and publish it:  android/release.sh ["what is new"]
#
# Published is what lies in data/phone. Paired phones find it when they next connect, load it
# through the tunnel and ask the user to install it. The version is the time in minutes, so it
# always grows.
#
# RELEASES=folder puts it somewhere else, to look at it first.
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck disable=SC1091
[ ! -f own.env ] || . ./own.env
to=$(realpath -m "${RELEASES:-../data/phone}")
code=$(($(date +%s) / 60))
name=$(date +%Y.%-m.%-d-%H%M)

published=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["file"])' "$to/latest.json" 2>/dev/null || true)
[ -z "$published" ] || [ -f "$to/$published" ] || { echo "$to/$published is missing." >&2; exit 1; }

APP_CODE=$code APP_NAME=$name ./build.sh testDebugUnitTest lintDebug assembleRelease
apk=$PWD/app/build/outputs/apk/release/app-release.apk

# Its name for Android, and the key it is signed with. With another one of either, no phone
# would take it as the next version of what it has.
identity() {
  docker run --rm -v "$1":/new.apk:ro personal-agent-android sh -c '
    cd /opt/android/build-tools/35.0.0
    ./aapt2 dump packagename /new.apk
    ./apksigner verify --print-certs /new.apk | sed -n "s/^.*certificate SHA-256 digest: //p" | head -1'
}
new=$(identity "$apk")
if [ -n "$published" ] && [ "$new" != "$(identity "$to/$published")" ]; then
  printf 'This is another app than the one published before:\n%s\nNothing was published.\n' "$new" >&2
  exit 1
fi
if [ -n "${APP_CERT:-}" ] && [ "$(tail -1 <<<"$new")" != "$APP_CERT" ]; then
  printf 'It is signed with another key than own.env says:\n%s\nNothing was published.\n' "$new" >&2
  exit 1
fi

mkdir -p "$to"
file=app-$code.apk
cp "$apk" "$to/$file"
# The description last and in one step: no phone sees a version whose file is not there yet.
python3 - "$to" "$code" "$name" "$file" "${1:-}" <<'PY'
import hashlib, json, os, sys
to, code, name, file, news = sys.argv[1:]
content = open(f"{to}/{file}", "rb").read()
about = {"code": int(code), "name": name, "file": file, "size": len(content)}
about |= {"sha256": hashlib.sha256(content).hexdigest(), "news": news}
with open(f"{to}/latest.json.new", "w") as out:
    json.dump(about, out, ensure_ascii=False)
os.replace(f"{to}/latest.json.new", f"{to}/latest.json")
PY
# One that a phone is just loading is the last one at most.
find "$to" -name 'app-*.apk' ! -name "$file" ! -name "${published:-none}" -delete
echo "Published $name ($code) in $to:"
echo "$new"
