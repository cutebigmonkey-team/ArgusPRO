# Production rollback

Rollback must preserve Cloudflare Access; never bypass authentication to restore service.

## Triggers

Rollback for sustained readiness failures, schema incompatibility, Access policy failure, tunnel instability, or missing collector data discovered during the change window.

## Procedure

1. Stop production traffic changes; retain the protected test hostname for diagnosis.
2. Restore the prior production DNS/tunnel ingress target recorded in the approved change plan. Do not expose ports 8090/8091 and do not publish SSH.
3. If only the application release is faulty, redeploy the previously tested immutable ArgusPro image/config. Do not roll back credentials into Git.
4. If a database migration was applied, follow that migration's reviewed down/forward-fix plan. This repository currently contains no migrations; never improvise destructive SQL.
5. Verify Access enforcement, process health, DB readiness, APIs, frontend assets, collectors and schedules.
6. Record the rollback reason and keep the VM stack stopped or isolated until corrected.

The old home PC is not an acceptable silent fallback. Using it temporarily requires an explicit, security-reviewed rollback decision and means the migration is not complete.
