# Copies outside the node

Backups of Pterodactyl are normally stored on the node itself, so they are lost together with its disk. The controller can keep a copy of the newest good backup of every map in S3 storage somewhere else, and restore a world from such a copy. Off by default.

You need [panel backups](PANEL_BACKUPS.md) with `verify` on, and a bucket at any provider with S3 storage, or your own S3 server in another place. A second disk or server in the same house does not protect against fire or theft.

## Turn it on

1. Make a **private** bucket and a key that can only use this bucket. The key needs the rights to list the bucket, and to read, write and delete files in it.
2. Make the file `secrets/offsite.key` in the files of the controller, with two lines: the access key and the secret key. Do not put them in the configuration.
3. Add `offsite` to the `backup` section of `config/controller.json`:

```json
"backup": {
  "enabled": true,
  "method": "panel",
  "offsite": {
    "endpoint": "https://s3.eu-central-1.example.com",
    "region": "eu-central-1",
    "bucket": "my-ark-backups",
    "prefix": "ark-cluster",
    "retain": {"last": 7, "daily": 14, "weekly": 8}
  }
}
```

4. Type `config reload` and then `check`. `check` looks whether the storage answers.
5. Make a backup. The first copy proves that writing works.

| Setting | Meaning |
| --- | --- |
| `endpoint` | HTTPS address of the storage, without the name of the bucket. HTTP is only allowed for a private IP address. |
| `region` | The region your provider gives. Some use `auto` or `us-east-1`. |
| `bucket` | Name of the bucket |
| `prefix` | Folder in the bucket; `ark-cluster` when left out. **Two controllers must never use the same folder.** |
| `retain` | Which copies to keep, like [Clean up](PANEL_BACKUPS.md#clean-up). When left out, nothing is removed. |

## What it does

- After every backup, and at least once an hour, it copies the newest backup of each map that was read back. Older backups are not copied afterwards.
- The file goes straight from the node to the storage and uses no disk space of the controller.
- The copy is then **downloaded again and read completely**. Only then it counts. A damaged copy is removed and made again.
- If the storage does not answer, it tries again after 5 minutes, 15 minutes and then every hour. Backups, stops and restarts never wait for a copy.
- Removing a backup in the panel does not remove the copy. Old copies are removed only by `retain`, directly after a new one was read back.

Every copy is uploaded once and downloaded once. Some providers charge for downloads.

Copies are not encrypted by the controller. Anyone with the key can read the worlds and remove the copies. Turn on versioning or object lock at the provider if you want protection against a stolen key.

The newest copy per map, and a copy that failed, are shown under **Backups** in the dashboard. Discord events: `backup_copied` and `backup_copy_failed`.

## Restore from a copy

The steps and the safety are the same as for [a normal restore](PANEL_BACKUPS.md#restore-a-world): the map must be offline, the copy is checked first, a safety backup is made, and the map is not started.

This needs two extra permissions for the API account on that map: **File > Create** and **File > Delete**. They let somebody who steals the API key change or remove all files of the map, so give them only when you need to restore, and take them away afterwards.

The controller sends the file to the map, unpacks it there, compares the sizes of the files, and removes the file it sent. It checks the bytes that it sends as well, and unpacks nothing when they differ from the copy that was checked. Wings accepts files up to 100 MB by default. Is a backup larger, then raise `upload_limit` in the configuration of Wings, and the limit of a proxy in front of it.

### When the node is lost

1. Make the map again in the panel, with the same start settings, and install it. Do not start it.
2. Give it a backup limit and give the API account its permissions. Put the new server ID in the configuration of the controller **under the same name as before**: copies are found by that name.
3. Is the controller lost too, then install it again with the same `backup.offsite` and `secrets/offsite.key`.
4. Select **Restore newest…** under **Backups > Copies outside the node**.

A copy has the world, survivors and tribes of one map. It does not have game settings, mods or the shared CrossARK folder, so save those somewhere else yourself.

You can also download a copy from the storage and unpack it in the panel. It is a normal `.tar.gz` with the same folders as the server.

## Console

| Command | Result |
| --- | --- |
| `backup offsite` | List the copies with their ID |
| `backup offsite now` | Look now for backups that have no copy |
| `backup offsite verify island` | Download the newest copy and read it completely |
| `backup offsite restore island 1a2b3c4d` | Show what a restore would do; add `confirm` to do it |

## Problems

| Message | Cause |
| --- | --- |
| the storage refuses the key, or the key may not do this | Wrong key, missing rights, or the clock of the controller is more than 15 minutes wrong |
| the storage refuses the request; check the region and the endpoint | Wrong region, or an endpoint that belongs to another one |
| the storage does not know this bucket or file | Wrong bucket name |
| the storage cannot be reached | Wrong address, no internet, or a certificate that is not trusted |
| the node refused the file | The backup is larger than the upload limit of Wings |
