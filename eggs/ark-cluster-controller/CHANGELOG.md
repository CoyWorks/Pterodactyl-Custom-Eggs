# Changelog

## 0.2.0-dev — Health monitoring

- Opt-in read-only resource polling, optional A2S_INFO query with challenge, metrics and cached status.
- In-process power intent, startup grace, stale samples, exponential backoff and debounced structured events.
- No automatic power recovery, player-based decisions or Discord delivery yet.

## 0.2.0-dev — Direct RCON save hotfix

- Fresh private-network RCON session per SaveWorld command; require exact positive ARK confirmation.
- Authentication/connection/response errors abort stops and restarts, no console fallback.
- Per-map protected RCON key files, timeouts and migration documentation.

## 0.2.0-dev — Cluster management

- Runtime map roster and named groups; per-map enable/disable.
- Validated Client API access for new/changed/enabled maps, without power signals.
- Serialized operations and configuration changes, atomic config writes and last-active configuration backup.
- Non-disruptive configuration reload, backwards-compatible with v0.1.0.
- Optional endpoint metadata for future health/player monitoring (no probes or RCON yet).

## 0.1.0 — 2026-12-26

- Initial generalized private preview of the ARK cluster controller Egg.
- Configurable API origin, map identifiers, save command, wait times and concurrency.
- Read-only initial configuration and secure key file.
- Two-stage pre-stop saves, no new stop signals on save failure, graceful stop verification and restart gating.
- Incomplete shutdown guard and mocked regression tests.
- Self-contained Egg generator with installation and operational documentation.

The predecessor was deployed on a real Pterodactyl 1.x panel. This generalized version is not yet a production-certified release; import and live power transitions require integration testing.
