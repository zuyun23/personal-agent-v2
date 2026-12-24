#!/bin/bash
# Build the phone app inside Docker and run its tests:  android/build.sh [gradle tasks]
# Default: unit tests, then an app for trying out at android/app/build/outputs/apk/debug/.
#
# What is special about one installation (the name of the app on the phone, where its signing
# key is kept) stands in android/own.env, which is not in the repository; see own.env.example.
# Keep the volume with the signing key: without it no phone takes the next version.
set -euo pipefail
cd "$(dirname "$0")"
given=(APP_CODE APP_NAME AGENT_SERVER)
before=$(for name in "${given[@]}"; do [ -z "${!name:-}" ] || printf '%s=%q\n' "$name" "${!name}"; done)
# shellcheck disable=SC1091
[ ! -f own.env ] || { set -a; . ./own.env; set +a; }
eval "$before"
docker build -q -t personal-agent-android - < Dockerfile.build >/dev/null
# --init: when this is stopped, what runs inside stops too.
docker run --rm --init --network "${NETWORK:-bridge}" -v "$PWD":/src -v "$PWD/../scripts":/scripts:ro \
    -v "${GRADLE_VOLUME:-personal-agent-gradle}":/cache/gradle \
    -v "${KEY_VOLUME:-personal-agent-key}":/root/.android \
    -e APP_ID -e APP_STORE -e APP_LAUNCHER -e APP_CODE -e APP_NAME -e AGENT_SERVER \
    personal-agent-android sh -c "
        # Robolectric keeps the Android systems it simulates there.
        mkdir -p /cache/gradle/m2 && ln -sfn /cache/gradle/m2 /root/.m2
        gradle --no-daemon -q ${*:-testDebugUnitTest assembleDebug}; status=\$?
        chown -R $(id -u):$(id -g) /src/app/build /src/build /src/.gradle /src/.kotlin 2>/dev/null
        exit \$status"
