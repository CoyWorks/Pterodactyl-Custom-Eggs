# ARK: Survival Evolved CrossARK considerations

The controller manages lifecycle only; it does not configure CrossARK, move dinosaurs, copy world data or create a coordinated cluster backup.

For an ARK cluster, use a distinct map-specific server and unique game/peer, query and RCON allocations for each instance. Configure an identical cluster ID and a shared writable transfer directory, for example via a Pterodactyl mount approved on Wings. Keep each map's world files in its own server volume. Limit mount access to the intended ARK servers; the controller does not need the cluster mount.

Before changing cluster settings, stop the relevant maps gracefully and take verified backups of world saves, player profiles, tribes, configuration and shared transfer data. Do not copy one map's world-save file over another map or assume per-map snapshots are a consistent cluster rollback. A coordinated rollback needs compatible map and transfer-storage snapshots with the cluster quiesced.

A save-before-stop reduces the risk of losing progress but does not by itself establish an atomic snapshot across maps. Test transfer of a low-value item or tame before moving valuable dinosaurs or player data. Preserve existing map archives until travel and restore workflows have been verified.

See the [ARK Dedicated Server Setup wiki](https://ark.wiki.gg/wiki/Dedicated_server_setup) for game port and server setup information.
