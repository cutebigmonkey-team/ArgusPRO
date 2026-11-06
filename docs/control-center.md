# Owner control protocol

`ops/hostless/control.py` is called inside the current archive writer, after acquiring its existing PostgreSQL lock. It adds no web server, paid dependency, alternate scheduler, or client-side secret.

Commands are Drive files in the existing private archive. Google's atomic file metadata supplies both the description and the authenticated last modifier. Only the archive owner's modifier ID is authorized; request bodies cannot choose identities or roles. Unknown sources/options and invalid ranges fail closed. Revision conflicts and replays are rejected. The audit never retains invalid patches or credential values.

The existing database schema receives additive `CREATE TABLE IF NOT EXISTS` migrations for:

- `runtime_control`: committed revision and configuration.
- `runtime_control_audit`: receipt, actor, timestamp, result, revision and accepted patch.
- `runtime_control_files`: ID of the private owner-only state document.

The state document is created in the worker owner's My Drive, outside the archive's inherited ACL. `control-locator.json` in the archive points to it. Publication refuses a shared, trashed or nonowned state file. The worker must own the archive, confirmed by the read-only deployment preflight. The state contains actual scheduler rows, last-success/check data, registry adapter flags and a successful database-read timestamp, rather than synthesized availability.

Supported commands:

```json
{"format":"argus-control-command-v1","revision":0,"action":"update","patch":{"sources":{"existing-source-id":{"enabled":true,"priority":2,"interval":600,"retry_limit":3,"retry_delay":900}}}}
```

`test_ai` performs a real TypeSafe models request without publication text or generation. Only documented models returned by that request can subsequently be chosen. `update.ai` accepts `enabled`, `model`, `concurrency` (1–2), `max_posts` (1–16), `interval` (300–86400 seconds). Existing lower environment limits remain caps. `retry_source` takes exactly one empty source patch and resets its failure budget while preserving its existing deadline/circuit cooldown.

Source configuration enters `ScheduleStore.sync`, admission ordering and `acknowledge`; cursors still advance only after verified archive delivery. Disabled platform adapters stay unavailable. The worker publishes receipts only after its current cycle and scheduler configuration have been processed; the UI must never equate command upload with application.

No production migration/deployment or live configuration change was performed by this task. Hostless tests passed locally; production RBAC, ACL and scheduler/provider acceptance must be verified after owner-approved deployment. Personal settings/schema are handled by the paired cloud UI and Google Drive ownership, not this worker. The historical local HTTP auth backend is unchanged.
