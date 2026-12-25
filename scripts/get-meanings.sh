#!/bin/bash
# Gets the small model that finds notes by what they mean, about 92 MB, into data/models. Without
# it notes are found by the words they share, and nothing else is different.
#
#   scripts/get-meanings.sh
#   MODELS_FROM=https://hf-mirror.com scripts/get-meanings.sh     from somewhere else
#
# It is bge-small-zh-v1.5 by BAAI, under the MIT license. What arrives has to be exactly the
# version this was tried with. Afterwards: docker compose up -d --force-recreate app
set -euo pipefail
cd "$(dirname "$0")/.."

NAME=bge-small-zh-v1.5
FROM=${MODELS_FROM:-https://huggingface.co}/BAAI/$NAME/resolve/7999e1d3359715c523056ef9478215996d62a620
TO=data/models/$NAME
SUMS="\
3853a7979202c348751b753e36f579c41d8da7d36af617d3d907e1fc9b441f2a  config.json
48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26  tokenizer.json
354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026  model.safetensors"

right() { (cd "$1" && sha256sum --check --quiet <<< "$SUMS") 2> /dev/null; }

if [ -d "$TO" ] && right "$TO"; then
    echo "already there: $TO"
    exit 0
fi
if [ -e "$TO" ]; then
    echo "$TO is there but not right: move it away first" >&2
    exit 1
fi
part=$(mktemp -d "data/models/.$NAME.XXXXXX")
trap 'rm -rf "$part"' EXIT
while read -r _ file; do
    curl --fail --location --retry 3 --proto '=https' --output "$part/$file" "$FROM/$file"
done <<< "$SUMS"
right "$part" || { echo "what arrived is not the version this was tried with" >&2; exit 1; }
# The app reads them as somebody else.
chmod 644 "$part"/*
chmod 755 "$part"
mv "$part" "$TO"
trap - EXIT
echo "there now: $TO"
