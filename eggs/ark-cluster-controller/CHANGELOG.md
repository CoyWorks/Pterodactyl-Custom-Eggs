# Changelog

## 0.1.0 — 2026-12-26

- Initial generalized private preview of the ARK cluster controller Egg.
- Configurable API origin, map identifiers, save command, wait times and concurrency.
- Read-only initial configuration and secure key file.
- Two-stage pre-stop saves, no new stop signals on save failure, graceful stop verification and restart gating.
- Incomplete shutdown guard and mocked regression tests.
- Self-contained Egg generator with installation and operational documentation.

The predecessor was deployed on a real Pterodactyl 1.x panel. This generalized version is not yet a production-certified release; import and live power transitions require integration testing.
