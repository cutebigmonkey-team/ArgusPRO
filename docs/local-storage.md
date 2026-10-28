# Local PC storage without an agent or SSH

`D:\argusDB` holds PostgreSQL data, packages and media. Nothing scrapes social
networks on the PC. No SSH server, scheduled task, background downloader or
Windows service is installed. PostgreSQL listens on `127.0.0.1:55432` only.

## Use

- Run `D:\argusDB\Receive-From-GitHub.cmd` to download the latest unexpired
  `argus-package` artifact from a successful `storage-package.yml` run on `backend_argusPRO`
  in `cutebigmonkey-team/ArgusPRO`, verify it and import it. The process then exits.
- Alternatively drag a downloaded **inner Argus package ZIP** onto
  `D:\argusDB\Import-Package.cmd`. A GitHub artifact download wraps `package.zip`
  inside another ZIP: extract that one file first for this manual option.
- `Stop-PostgreSQL.cmd` stops the local database. Import starts it again when
  needed. There is no automatic launch at Windows startup.
- GitHub authentication uses the existing Git Credential Manager sign-in,
  or `ARGUS_GITHUB_TOKEN` supplied for the current process (Actions read access).
  Tokens are not stored in the importer configuration or passed to artifact CDN hosts.

**Collection/export is not yet connected.** The included workflow publishes
`argus-sample-package`, containing two clearly synthetic posts and one tiny PNG,
for end-to-end testing. Ordinary import refuses sample packages unless
`--allow-sample` is explicitly supplied. Never treat these samples as collected
social-network information. Real collection must produce `argus-package` using
the format below; the ordinary receive command reports absence until then.

## Storage and integrity

- `postgres/`: database cluster; database `argus`, schema `argus_archive`.
- `media/ab/<sha256>`: immutable content, shared across posts and packages.
- `inbox/`: downloaded packages; `receipts/`: completed-import reports.
- `private/`: locally generated database credentials, restricted to the current
  Windows user and SYSTEM. Do not commit or upload this directory.
- `logs/postgres.log`: database diagnostics.

Each manifest lists exact sizes and SHA-256 digests. Validation rejects altered,
missing, duplicate, extra, unsafe-path or oversized ZIP entries before publishing
media or modifying PostgreSQL. Downloads additionally verify GitHub's artifact
digest. Hashes detect corruption; a local ZIP's self-contained manifest is not a
digital signature establishing who created it.

The manifest digest identifies a package. A database transaction records its
receipt and all rows atomically. Reimport returns `already_imported` without
inserting duplicate rows. Repackaged posts deduplicate by `canonical_key`; only
newer `observed_at` data replaces an existing post. Media deduplicates by SHA-256.
Historical post/media links are retained. A crash before SQL commit can leave
unreferenced immutable media, reused safely on retry. Concurrent imports on this
PC are excluded by an OS file lock; PostgreSQL also serializes import transactions.

This archive schema is separate from the legacy Supabase schema. The authenticated local shell reads this archive through a loopback-only API;
the public Pages shell has no connection to it.

## Package format and producer

ZIP contains `manifest.json`, `posts.jsonl`, and optional `media/<sha256>` files.
Each post has `canonical_key`, `platform`, `post_url`, `text`, `observed_at`
(ISO timestamp with timezone), optional `published_at`, and `media` (SHA-256 list).
Use globally stable canonical identities, e.g. `telegram:channel-id:message-id`.
Preserve collector identity instead of generating a new key each run.

```sh
python ops/local-storage/storage.py pack --posts posts.jsonl --media downloaded-media --output package.zip
```

The packer computes the complete manifest and validates the result. Collection
must download media remotely into the package; the PC never follows post/media
URLs. After packing, upload just `package.zip` with `actions/upload-artifact` and
artifact name `argus-package`. Configure `--workflow` if export uses another file.

Limits: 2 GiB compressed, 4 GiB total expanded, 512 MiB per file, 64 MiB post list,
100,000 posts and fewer than 10,000 payload files per package. Split larger exports.

## Reinstall and verification

Use the complete installer described in [single-pc.md](single-pc.md).
The storage-only bootstrap is `ops/local-storage/setup-local.ps1 -Root D:\argusDB`. It uses
official pinned Python 3.13.17 and EDB PostgreSQL 17.11 archives with checksum
verification. It refuses to overwrite an existing cluster. No admin privileges
or firewall changes are required for normal local use. The installer needs write
access to the selected disk and network access for runtime downloads.

Tests use a separate database named exactly `argus_storage_test`; they never reset
the working `argus` database. Set standard `PG*` variables and
`ARGUS_TEST_DATABASE=1`, then run `python -m unittest discover -s ops/local-storage -v`.
