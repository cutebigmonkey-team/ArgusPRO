# Home PC dependency checklist

This is an operational gate, not a repository-only check. Run it on the home PC and VM and attach redacted evidence to the change record.

The read-only old-version audit identified concrete Windows task families that require verification: collector/sites parsing, PostgreSQL tunnel, AI runtime/gateway, search runtime/gateway and Wrangler credential refresh.

- [ ] Inventory running containers (`docker ps`) and Compose projects (`docker compose ls`).
- [ ] Inventory system services and timers (`systemctl --type=service --state=running`, `systemctl list-timers`).
- [ ] Inventory user and root cron/at jobs.
- [ ] Search process command lines for ArgusPro, collectors, parsers, schedulers, cloudflared, PostgreSQL clients, and automation scripts.
- [ ] Check GitHub repository/organization settings for self-hosted runners; move/replace them and prove the home runner is offline.
- [ ] Check home-PC environment files, credential stores, SSH tunnels, firewall/NAT rules, and Cloudflare services for production dependencies without copying secrets into evidence.
- [ ] Identify every collector/parser input, output, schedule, checkpoint and retry queue; deploy it on the VM or explicitly retire it.
- [ ] Inventory tasks under the old Argus Task Scheduler path and record whether each sites collector, PostgreSQL tunnel, AI gateway, search gateway and token-refresh task is running, disabled or deleted.
- [ ] Decide and document the VM destination or retirement for every old Compose service: Redis, Kafka, OpenSearch, Prometheus, Grafana, normalizer, health monitor, scheduler, collectors, comments workers and AI runtime.
- [ ] Transfer required collector browser profiles/cookies through an approved secret channel; never commit them or copy the old `.env` files wholesale.
- [ ] Confirm Supabase connection logs show only expected VM/cloud addresses after a full job cycle.
- [ ] Power off or disconnect the home PC for a representative period and verify site, APIs, scheduled ingestion, tunnel, and deployments continue.
- [ ] Revoke and rotate all old tunnel tokens because old PowerShell launchers place them on command lines; also rotate database, D1/Wrangler, platform, AI and search credentials stored on the home PC. Then securely remove obsolete runtime files.

Until every applicable item is checked, the home-PC-independent migration remains **blocked**.
