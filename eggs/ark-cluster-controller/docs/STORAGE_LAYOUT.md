# Runtime file placement and migration

**Status:** built for 0.6.0. The operator's view is in [Upgrading](UPGRADING.md#layout-change-in-060).

## Layout

```text
/home/container/
  controller.py                 # start file; the startup command is unchanged
  ark_setup.py                  # start file of the guided setup
  app/                          # program, replaced as a whole by the installer
    ark_*.py
    web/                        # index.html, style.css, app.js
  config/                       # 0755: controller.json, controller.json.previous, webui.json
  secrets/                      # 0700: *.key, each 0600
  data/                         # 0700: controller.sqlite3 (operations and wanted state), scheduler-state.json, markers
  pre-install.*.bak/            # previous program version, without user files
```

## Program

- `build_egg.py` lists every shipped file in `MODULES`; a test fails when a file in `app/` is missing from it.
- `install.sh` stages the complete version, swaps `app/`, then replaces the start files and moves modules of 0.5 and older to the backup folder. If a step fails, it restores the previous version.
- The dashboard reads its three files once at start. Requests only choose from that fixed list and never open a file.
- Modules keep their `ark_` names, because the host-side backup bridge installs `ark_integrations.py` separately. Split them into subpackages only when a feature needs it.
- Host-side backup tools and the bridge are separate from the controller egg. Do not mix host files into the Pterodactyl runtime.

## User files

- `app/ark_paths.py` is the only place that knows the folders. Use `locate(root, name)` for a new file and add its name to `DATA_FILES` or `CONFIG_FILES`.
- The controller moves files, not the installer. It runs with the right account, and an installed but not yet started version changes nothing.
- It first checks every file and then renames them. Different versions of a configuration or key file stop the start; for files the controller writes itself, the newest wins and the other is kept as `.older`. An untouched example configuration never replaces a real one.
- Symbolic links are refused, for files and for the three folders.
- `update prepare rollback` moves the files back at the stop. Data of features that 0.5.0 does not know stays in `data/`.
- Users with access to **Files** in the panel can still read the keys. The folder protects against backups, mistakes and other accounts, not against the owner.

## Explicit non-goals for the migration

- No Docker migration, no auto deployment to live maps, no move of actual `.ark` saves or CrossARK mount.
- No new application framework required; keep Python standard library unless a particular feature justifies a dependency.
- No unconditional decryption/rotation of existing user keys; no deletion of `*.pre-install.*.bak` without a documented retention/migration decision.
- No public unauthenticated static directory or exposing secrets through web routes.
