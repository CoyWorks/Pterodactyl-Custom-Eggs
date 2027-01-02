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
        for file in $starters; do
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
    # An older version may not read newer settings or history, so going back needs these too. Never keys.
    for folder in config data; do
        if [ -d "$folder" ]; then cp -pR "$folder" "$backup/$folder"; fi
    done
    # This order leaves a version that can start at almost every point, even after a kill.
    if [ -e app ]; then mv app "$backup/app"; fi
    mv "$new/app" app
    app_replaced=1
    for file in $starters; do mv -f "$new/$file" "$file"; done
    rm -rf "$backup/app/__pycache__"
    if rmdir "$backup" 2>/dev/null; then :; else echo "The previous version was saved in $backup."; fi
fi
finished=1

if [ ! -e config/controller.json ]; then
    mkdir -p config
    cp "$source_dir/controller.example.json" config/controller.json
    chmod 755 config
fi
if [ -f config/controller.json ]; then chmod 644 config/controller.json; fi

touch .pteroignore
grep -Fxq 'secrets/' .pteroignore || printf '%s\n' 'secrets/' >> .pteroignore
for key in secrets/*.key; do
    if [ -f "$key" ]; then chmod 600 "$key"; fi
done

echo "Installed ARK Cluster Controller $(cat "$source_dir/VERSION"). Existing configuration and keys were kept."
