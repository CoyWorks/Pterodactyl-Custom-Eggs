#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build the PTDL_v2 egg and the release bundle that it downloads."""
import argparse
import gzip
import hashlib
import io
import json
import re
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "app"))
from ark_updates import BUNDLE, TAG_PREFIX, version_key

DEST = HERE / "egg-ark-cluster-controller.json"
MODULES = ("controller.py", "ark_setup.py",  # start files in the server root
           "app/ark_controller.py", "app/ark_discord_bot.py", "app/ark_integrations.py", "app/ark_game.py", "app/ark_inventory.py", "app/ark_join.py", "app/ark_journal.py", "app/ark_maintenance.py", "app/ark_offsite.py", "app/ark_paths.py", "app/ark_access.py", "app/ark_activity.py", "app/ark_backups.py", "app/ark_mod_list.py", "app/ark_mods.py", "app/ark_player_list.py", "app/ark_profiles.py", "app/ark_recovery.py", "app/ark_save_verification.py",
           "app/ark_schedules.py", "app/ark_settings.py", "app/ark_sleep.py", "app/ark_settings_catalog.py", "app/ark_settings_edit.py",
           "app/ark_setup.py", "app/ark_updates.py", "app/ark_web.py",
           "app/web/index.html", "app/web/style.css", "app/web/app.js")
VERSION_FILE = "app/ark_integrations.py"
VERSION_LINE = re.compile(r'^CONTROLLER_VERSION = "([0-9A-Za-z.-]+)"$', re.MULTILINE)

# Only locates, verifies and unpacks a release. Installation logic lives in the
# bundle, so later releases can change it without importing a new egg.
INSTALLER = """#!/bin/ash
set -eu
VERSION="${VERSION:-@VERSION@}"
REPO="CoyWorks/Pterodactyl-Custom-Eggs"
PREFIX="@PREFIX@"
BUNDLE="@BUNDLE@"

download() {
    echo "Downloading $2"
    if ! curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 15 --max-time 120 -o "$1" "$2"; then
        echo "ERROR: download failed. Check VERSION and the connection to GitHub. Installed files were not changed."
        exit 1
    fi
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"

if [ "$VERSION" = latest ]; then
    # The repository also hosts other eggs, so GitHub's own "latest" is not usable.
    download releases.json "https://api.github.com/repos/$REPO/releases?per_page=100"
    VERSION=$(jq -r --arg prefix "$PREFIX" --arg bundle "$BUNDLE" '
        [.[] | select((.draft or .prerelease) | not)
             | select(any(.assets[]; .name == $bundle))
             | .tag_name | select(startswith($prefix)) | ltrimstr($prefix)
             | select(test("^v[0-9]+[.][0-9]+[.][0-9]+$"))]
        | max_by(ltrimstr("v") | split(".") | map(tonumber)) // empty' releases.json)
    if [ -z "$VERSION" ]; then
        echo "ERROR: no stable release found. Set VERSION to a specific release. Installed files were not changed."
        exit 1
    fi
fi
case "$VERSION" in
    *[!A-Za-z0-9.-]*) echo "Invalid VERSION; use latest or a release such as v1.0.0."; exit 1 ;;
    v[0-9]*) ;;
    *) echo "Invalid VERSION; use latest or a release such as v1.0.0."; exit 1 ;;
esac

url="https://github.com/$REPO/releases/download/$PREFIX$VERSION"
download "$BUNDLE" "$url/$BUNDLE"
download "$BUNDLE.sha256" "$url/$BUNDLE.sha256"
if ! sha256sum -c "$BUNDLE.sha256"; then
    echo "ERROR: checksum mismatch. Installed files were not changed."
    exit 1
fi
mkdir bundle
tar -xzf "$BUNDLE" -C bundle
sh bundle/install.sh /mnt/server
"""


def version():
    """Version of this source; a development version until a release tag replaces it."""
    return "v" + VERSION_LINE.search((HERE / VERSION_FILE).read_text(encoding="utf-8"))[1]


def tag_version(tag):
    """Version named by a release tag, such as ark-cluster-controller-v1.0.0-rc.1."""
    text = tag.removeprefix(TAG_PREFIX)
    if text == tag or not text.startswith("v") or not version_key(text) or text.endswith("-dev"):
        raise SystemExit(f"Invalid release tag {tag!r}; expected {TAG_PREFIX}vX.Y.Z or {TAG_PREFIX}vX.Y.Z-rc.N")
    return text


def notes(release):
    """Changelog section for a release. Until it has its own section, that is Unreleased."""
    text = (HERE / "CHANGELOG.md").read_text(encoding="utf-8")
    for name in (release[1:], release[1:].partition("-")[0], "Unreleased"):
        section = re.search(rf"^## {re.escape(name)}(?: [^\n]*)?\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
        if section and section[1].strip():
            break
    else:
        raise SystemExit(f"CHANGELOG.md has no section for {release[1:]} and no Unreleased section")
    # Relative links do not work on a release page.
    base = f"https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/blob/{TAG_PREFIX}{release}/eggs/{HERE.name}/"
    return re.sub(r"\]\((?!https?:|#)", "](" + base, section[1].strip())


def bundle(release=None):
    """Return a reproducible tar.gz: fixed order, owner, mode and time."""
    release = release or version()
    names = (*MODULES, "controller.example.json", "install.sh")
    files = {name: (HERE / name).read_text(encoding="utf-8").encode("utf-8") for name in names}
    files[VERSION_FILE] = VERSION_LINE.sub(f'CONTROLLER_VERSION = "{release[1:]}"', files[VERSION_FILE].decode()).encode()
    files["LICENSE"] = (HERE.parents[1] / "LICENSE").read_bytes()
    files["MODULES"] = ("\n".join(MODULES) + "\n").encode()
    files["VERSION"] = (release + "\n").encode()
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as stream:
        with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name, raw in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(raw)
                tar.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def build(release="latest"):
    """The egg. The one in the repository installs the newest stable release; a published one its own version."""
    return {
        "_comment": "Generated by build_egg.py. Do not edit manually.",
        "meta": {"version": "PTDL_v2", "update_url": None},
        "exported_at": "2026-12-26T00:00:00+00:00",
        "name": "ARK Cluster Controller",
        "author": "maintainer@example.invalid",
        "description": "Controls a configurable cluster using the Pterodactyl Client API, with pre-stop saves. Read-only by default.",
        "features": [],
        "docker_images": {"Python 3.12": "ghcr.io/pterodactyl/yolks:python_3.12"},
        "file_denylist": [],
        "startup": "python3 -u /home/container/controller.py",
        "config": {
            "files": "{}",
            "startup": json.dumps({"done": "ARK Cluster Controller ready"}),
            "logs": "{}",
            "stop": "shutdown",
        },
        "scripts": {"installation": {
            "script": INSTALLER.replace("@VERSION@", release).replace("@BUNDLE@", BUNDLE).replace("@PREFIX@", TAG_PREFIX),
            "container": "ghcr.io/pterodactyl/installers:alpine", "entrypoint": "ash"}},
        "variables": [{
            "name": "Controller version",
            "description": "Release to install, such as v1.0.0, or latest for the newest stable release. Takes effect on Reinstall. Stop the controller first; see the installation guide.",
            "env_variable": "VERSION",
            "default_value": release,
            "user_viewable": True,
            "user_editable": True,
            "rules": "required|string|max:32|regex:/^[A-Za-z0-9.-]+$/",
            "field_type": "text",
        }],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="fail if the committed egg is out of date")
    group.add_argument("--release", metavar="DIR", type=Path, help="write the egg, bundle and checksum to DIR")
    group.add_argument("--notes", action="store_true", help="print the changelog section for the release")
    parser.add_argument("--tag", help="release tag that decides the version, such as ark-cluster-controller-v1.0.0-rc.1")
    args = parser.parse_args()
    release = tag_version(args.tag) if args.tag else version()
    egg = json.dumps(build(), indent=4) + "\n"
    if args.notes:
        print(notes(release))
    elif args.release:
        args.release.mkdir(parents=True, exist_ok=True)
        raw = bundle(release)
        (args.release / BUNDLE).write_bytes(raw)
        (args.release / (BUNDLE + ".sha256")).write_text(f"{hashlib.sha256(raw).hexdigest()}  {BUNDLE}\n", newline="\n")
        (args.release / DEST.name).write_text(json.dumps(build(release), indent=4) + "\n", encoding="utf-8", newline="\n")
        print(f"Release files for {release} written to {args.release}")
    elif args.check:
        if json.loads(DEST.read_text(encoding="utf-8")) != json.loads(egg):
            raise SystemExit("Generated egg is out of sync. Run build_egg.py.")
        print("Egg matches source.")
    else:
        DEST.write_text(egg, encoding="utf-8", newline="\n")
        print(DEST)


if __name__ == "__main__":
    main()
