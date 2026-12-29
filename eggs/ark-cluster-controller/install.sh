#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Install or update the controller from an extracted, verified release bundle.
# Usage: install.sh TARGET_DIRECTORY
# Preserves configuration, keys and scheduler state. POSIX sh; no network access.
set -eu

source_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
target=${1:?Usage: install.sh TARGET_DIRECTORY}
stamp=$(date +%Y%m%d%H%M%S)
cd -- "$target"

# Stage everything on the target file system before replacing anything.
modules=$(cat "$source_dir/MODULES")
trap 'rm -f .controller-new.*' EXIT
for file in $modules; do
    cp "$source_dir/$file" ".controller-new.$file"
    chmod 644 ".controller-new.$file"
done
for file in $modules; do
    if [ -f "$file" ] && ! cmp -s "$file" ".controller-new.$file"; then
        cp -p "$file" "$file.pre-install.$stamp.bak"
    fi
    mv -f ".controller-new.$file" "$file"
done

if [ ! -e controller.json ]; then
    cp "$source_dir/controller.example.json" controller.json
fi
chmod 644 controller.json

touch .pteroignore
for pattern in 'api.key' 'rcon.*.key' 'backup.key' 'discord.*.key' 'webui.key'; do
    grep -Fxq "$pattern" .pteroignore || printf '%s\n' "$pattern" >> .pteroignore
done
for key in api.key backup.key webui.key rcon.*.key discord.*.key; do
    if [ -f "$key" ]; then chmod 600 "$key"; fi
done

echo "Installed ARK Cluster Controller $(cat "$source_dir/VERSION"). Existing configuration and keys were kept."
