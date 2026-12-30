#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Install or update the controller from an extracted, verified release bundle.
# Usage: install.sh TARGET_DIRECTORY
# Preserves configuration, keys and scheduler state. POSIX sh; no network access.
set -eu

source_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
target=${1:?Usage: install.sh TARGET_DIRECTORY}
cd -- "$target"

files=$(cat "$source_dir/MODULES")
starters="controller.py ark_setup.py"
# Up to 0.5 all modules were in the server root.
legacy="ark_integrations.py ark_maintenance.py ark_save_verification.py ark_updates.py ark_web.py ark_web_assets.py"
new=.controller-new
backup=
app_replaced=
finished=

cleanup() {
    status=$?
    trap - EXIT
    set +e
    if [ -z "$finished" ] && [ -n "$backup" ]; then
        # Put the previous version back exactly as it was.
        if [ -n "$app_replaced" ]; then rm -rf app; fi
        if [ -e "$backup/app" ]; then mv "$backup/app" app; fi
        for file in $starters $legacy; do
            if [ -f "$backup/$file" ]; then cp -p "$backup/$file" "$file"; fi
        done
        echo "ERROR: installation failed. The previous version was restored; a copy is in $backup."
    fi
    rm -rf "$new"
    exit "$status"
}
trap cleanup EXIT

# Stage everything on the target file system before replacing anything.
rm -rf "$new"
mkdir "$new"
changed=
for file in $files; do
    if [ ! -f "$source_dir/$file" ]; then
        echo "ERROR: $file is missing from the release. Installed files were not changed."
        exit 1
    fi
    mkdir -p "$new/$(dirname -- "$file")"
    cp "$source_dir/$file" "$new/$file"
    if ! cmp -s "$file" "$new/$file"; then changed=1; fi
done
for file in $legacy; do
    if [ -f "$file" ]; then changed=1; fi
done
find "$new" -type d -exec chmod 755 {} +
find "$new" -type f -exec chmod 644 {} +

if [ -n "$changed" ]; then
    name=pre-install.$(date +%Y%m%d%H%M%S)
    count=0
    while [ -e "$name.$count.bak" ]; do count=$((count + 1)); done
    mkdir "$name.$count.bak"
    backup=$name.$count.bak
    for file in $starters; do
        if [ -f "$file" ]; then cp -p "$file" "$backup/$file"; fi
    done
    # This order leaves a version that can start at almost every point, even after a kill.
    if [ -e app ]; then mv app "$backup/app"; fi
    mv "$new/app" app
    app_replaced=1
    for file in $starters; do mv -f "$new/$file" "$file"; done
    for file in $legacy; do
        if [ -f "$file" ]; then mv "$file" "$backup/$file"; fi
    done
    rm -rf "$backup/app/__pycache__"
    if rmdir "$backup" 2>/dev/null; then :; else echo "The previous version was saved in $backup."; fi
fi
finished=1

# Files of older versions stay in the server root; the controller moves them at its next start.
if [ ! -e controller.json ] && [ ! -e config/controller.json ]; then
    mkdir -p config
    cp "$source_dir/controller.example.json" config/controller.json
    chmod 755 config
fi
for file in controller.json config/controller.json; do
    if [ -f "$file" ]; then chmod 644 "$file"; fi
done

touch .pteroignore
for pattern in 'secrets/' 'api.key' 'rcon.*.key' 'backup.key' 'discord.*.key' 'webui.key'; do
    grep -Fxq "$pattern" .pteroignore || printf '%s\n' "$pattern" >> .pteroignore
done
for key in api.key backup.key webui.key rcon.*.key discord.*.key secrets/*.key; do
    if [ -f "$key" ]; then chmod 600 "$key"; fi
done

echo "Installed ARK Cluster Controller $(cat "$source_dir/VERSION"). Existing configuration and keys were kept."
