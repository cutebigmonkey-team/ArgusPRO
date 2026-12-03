# Cloud control center — implementation and verification

This change targets the deployed Google OAuth → private Drive → Hostless/PostgreSQL architecture. It does not replace it with a new HTTP service. The historical local-auth/fixture SettingsPage remains a separate build target and has not been converted by this change.

## Interfaces

`ArgusCloud.control` mounts the existing WASM router's `/personalization`, `/profile`, `/settings`, `/help`, and `/notifications` routes. Both Settings entry points resolve to `/settings`. The cloud reader imports `preferences.mjs` in the main workspace, archive and monitor bundles.

`drive.mjs` adds `readIdentity`, `readPreferences`, `savePreferences`, `readControlState`, and `submitControl`. These use actual Google Drive REST requests, not fabricated `/api` responses. Identity comes from `about.user`; archive role comes from Google folder ownership/capabilities. User preferences are a private, owned My Drive file named `argus-user-settings-v1.json`, outside the shared archive. Reads reject shared files and duplicate names. Writes validate the complete schema, check the read version and confirm readback. The version check detects previously committed changes; it is not an atomic cross-device compare-and-swap. A same-time write on two devices still requires further concurrency hardening.

Global changes use `argus-control-command-v1.json` in the existing archive folder. Its description contains `format`, `action`, `revision` and a bounded `patch`. A write receipt is displayed as pending. Only a durable worker receipt can display applied/failed/rejected. `control-locator.json` points to a private owner-only state document; Drive denies other users access to that document. UI role checks are additional conveniences, not the worker's authorization boundary.

## Backend pairing

Requires the companion `codex/runtime-control-center` branch. Its `ops/hostless/control.py` verifies Google's `lastModifyingUser.permissionId` against archive ownership, validates commands, checks revisions and records receipts/audit in the existing PostgreSQL schema. `update`, `test_ai`, and `retry_source` are the supported actions. Source settings enter the existing scheduler; AI settings enter the existing TypeSafe worker. Existing platform admission, Retry-After, provider budgets, archive acknowledgements and secrets stay authoritative.

The controller creates three additive tables: `runtime_control`, `runtime_control_audit`, `runtime_control_files`. No production migration has been run by this task. The worker account must own the archive to publish the private diagnostics document. A read-only live check confirmed that condition on 2026-11-05.

## Validation

- Compile the existing cloud C++/WASM target; package with `ops/package_cloud.py`.
- `node --test frontend/cloud/*.test.mjs`: 41 passing tests at this revision's verification stage.
- Companion Hostless suite: 63 passing tests, including authorization, revision/replay handling, restart persistence, real scheduler admission/deadlines/priorities, and TypeSafe parameter forwarding.
- `node ops/test_control_center.cjs`: 28 passing browser scenarios using the actual compiled UI and archive renderer with explicitly synthetic adapters. No production OAuth, live writes or real AI requests occur in this test. Screenshots and results go to the workspace's `.control-qa` folder. The fixture server is test-only and is excluded from Pages packaging.
- Desktop and 390 px mobile layouts inspected. The browser test verifies navigation, settings/profile reload, rejected writes, notifications, pending command receipts, help search, theme, font, page size, media preferences, role UI restrictions keyboard focus, avatar upload/removal/size rejection, system-theme changes, within-group tab ordering and profile logout clearing. The sound button successfully invokes Web Audio; audible output has not been confirmed.

## Remaining acceptance work

The task is **not complete** against the user's production acceptance criteria. The production reader/worker have not been deployed. Live Google permission/readback, cross-account profile isolation, owner-only state access, real scheduler change/readback, provider models probe, audible sound, browser permission/notification delivery, start-page behavior and all order controls still need production/browser verification.

The control center/help are bilingual and common existing WASM UI labels have English translations; legacy dynamic phrases and some separate modules still need a complete localization audit. Tab ordering currently operates within the existing sidebar groups. Browser notifications work only while the authenticated page is open; there is no background Web Push service. TypeSafe supplies the existing analytics/report classification path; it does not accept generative-chat parameters. DeepSeek/local/chat/fallback adapters are absent from the audited worker configuration and are explicitly reported as unavailable. Google owns password/session management; links open the real Google account controls. No fictitious local account or provider is created.

The change was rebased onto frontend f7d73f2 and Hostless 2887e0e; the scheduler conflict was resolved while preserving one-shot request admission and explicit priorities. Check for any subsequent remote changes immediately before deployment. Preserve the configured owner writer and secrets. Validate in production with an owner and a separate reader, then restore any intentionally changed test settings. Do not report the overall request complete until those checks and the remaining functionality are resolved.

Google resource contracts used: https://developers.google.com/workspace/drive/api/reference/rest/v3/files and https://developers.google.com/workspace/drive/api/reference/rest/v3/about.

The earlier implementation was kept local. On 2026-11-06 the owner explicitly requested integration and production deployment, superseding that earlier instruction. The release audit and live acceptance evidence are recorded separately.
