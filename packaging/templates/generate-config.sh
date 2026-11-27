#!/bin/sh
set -eu
bundle=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for client in codex claude cursor dsh; do
    extension=json
    case "$client" in codex) extension=toml;; dsh) extension=cordis.yml;; esac
    "$bundle/slogic-mcp" config --client "$client" --output "$bundle/configs/$client.$extension"
done
