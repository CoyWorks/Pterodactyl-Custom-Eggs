# CoyWorks · Pterodactyl Custom Eggs

A collection of custom Pterodactyl eggs, controllers, installation tools and practical documentation for self-hosted game servers.

## Egg catalogue

| Egg | Purpose | Status |
| --- | --- | --- |
| [ARK Cluster Controller](eggs/ark-cluster-controller/README.md) | Manage multiple ARK: Survival Evolved map servers from a single console; save before stop/restart. | Experimental v0.3.1-dev |

## Getting started

Download the egg JSON from its directory, import it into a suitable Pterodactyl nest, create the server, configure the instance and test it in read-only mode first. Each egg has its own instructions and source.

## Repository conventions

- Each egg lives in its own directory under `eggs/`.
- Generated eggs are reproducible from source.
- Instance-specific configuration and API keys must never be committed.
- Test against a non-production environment before deploying to game servers.

This is an independently maintained collection; it is not affiliated with Pterodactyl or Studio Wildcard. The initial egg was derived from a working ARK controller; the generalized version still needs a real Pterodactyl integration test. The repository is private while the project is being validated. A public distribution license has not yet been selected.
