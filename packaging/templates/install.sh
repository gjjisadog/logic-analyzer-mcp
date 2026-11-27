#!/bin/sh
set -eu
bundle=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
installroot=${1:-"$HOME/.local/share/slogic-mcp"}
mkdir -p "$installroot"
installroot=$(CDPATH= cd -- "$installroot" && pwd)
if [ "$bundle" != "$installroot" ]; then
    case "$installroot/" in "$bundle/"*) echo "Choose a directory outside the extracted package" >&2; exit 1;; esac
    cp -R "$bundle/." "$installroot/"
fi
"$installroot/generate-config.sh"
printf 'Installed: %s\nClient configurations: %s/configs\n' "$installroot" "$installroot"
