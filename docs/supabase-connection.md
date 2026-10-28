# Supabase connection

The only supported data path is browser WASM → same-origin `/api` → Drogon → PostgreSQL. Never put the database password, anon key, or service-role key into the browser bundle.

## Choose the endpoint from the VM

Run these on the VM after copying the hostnames from Supabase Dashboard → Connect (do not paste credentials into shell history):

```sh
ip -6 route show default
getent ahosts DIRECT_HOST_FROM_DASHBOARD
getent ahostsv4 SESSION_POOLER_HOST_FROM_DASHBOARD
nc -vz DIRECT_HOST_FROM_DASHBOARD 5432
nc -vz SESSION_POOLER_HOST_FROM_DASHBOARD 5432
openssl s_client -connect SESSION_POOLER_HOST_FROM_DASHBOARD:5432 -starttls postgres -verify_return_error </dev/null
```

Use Direct Connection on port 5432 only with stable VM IPv6. Otherwise use the Supavisor **Session Pooler** on port 5432. Do not use Transaction Pooler port 6543: the persistent Drogon pool can use prepared statements.

## Provision runtime configuration

Copy the exact connection string from the dashboard. Do not invent or reconstruct it. Create `/opt/arguspro/secrets/arguspro.env` locally on the VM:

```dotenv
DATABASE_URL=
DB_POOL_SIZE=3
DB_CONNECT_TIMEOUT=10
DB_SSLMODE=verify-full
SUPABASE_CA_CERT_PATH=/run/secrets/supabase-ca.crt
ARGUS_DATA_MODE=supabase
ARGUS_COLLECTOR_MODE=shadow
```

Download the CA certificate from the authoritative Supabase connection documentation/dashboard and install it as `/opt/arguspro/secrets/supabase-ca.crt`. Set the directory to mode 700, both files to 600, and owner to `arguspro`. Never paste either credential into chat. Compose mounts the certificate read-only.

The application adds `sslmode`, `sslrootcert`, and `connect_timeout` to the runtime connection information. It clamps the pool to 2–5 connections. `/health` remains process-only; `/health/db` and `/ready` asynchronously run `SELECT 1` with three attempts and 250/500 ms exponential delays, return 503 on failure, and never expose libpq error text.

Validate without printing environment values:

```sh
docker compose config --quiet
docker compose up -d --build arguspro
curl -fsS http://127.0.0.1:8091/health
curl -fsS http://127.0.0.1:8091/health/db
curl -fsS http://127.0.0.1:8091/ready
docker compose ps
```

For an outage test, temporarily block database egress at the VM firewall, confirm `/health` stays 200 and both database endpoints become 503, then restore egress and confirm readiness recovers. Do not print container environment or the resolved Compose model in logs.
