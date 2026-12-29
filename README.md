# CoyWorks · Pterodactyl Custom Eggs

A collection of custom Pterodactyl eggs, controllers, installation tools and practical documentation for self-hosted game servers.

## Egg catalogue

| Egg | Purpose | Status |
| --- | --- | --- |
| [ARK Cluster Controller](eggs/ark-cluster-controller/README.md) | Manage multiple ARK: Survival Evolved map servers from one console or a private dashboard; save before stop/restart. [Quick start](eggs/ark-cluster-controller/docs/QUICKSTART.md). | [Releases](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/releases) |

## Getting started

Download the egg JSON from the [releases page](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/releases), import it into a suitable Pterodactyl nest, create the server, configure the instance and test it in read-only mode first. Each egg has its own instructions and source.

## Repository conventions

- Each egg lives in its own directory under `eggs/`.
- Each egg is released separately. Its tags start with the directory name, such as `ark-cluster-controller-v0.5.0`, and it has its own release workflow.
- Generated eggs are reproducible from source.
- Instance-specific configuration and API keys must never be committed.
- Test against a non-production environment before deploying to game servers.

This is an independently maintained collection; it is not affiliated with Pterodactyl or Studio Wildcard. The initial egg was derived from a working ARK controller; the generalized version has been tested on an isolated ASE/Pterodactyl staging cluster; see the controller changelog and staging acceptance guide for remaining validation.

## Security

Report vulnerabilities privately; see the [security policy](SECURITY.md).

## License

Copyright (C) 2026 CoyWorks. Licensed under the [GNU General Public License v3.0](LICENSE). You may use, change and share this software; if you distribute a modified version, you must share its source under the same license.
