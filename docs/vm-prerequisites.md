# VM prerequisites

## Docker session

`arguspro` is listed in the host `docker` group, but the agent process audited on 2026-07-23 did not inherit that group. Fully exit the SSH session, open a new SSH login, and restart the agent process. Verify `id -nG` contains `docker` and `docker info` shows the Server section. Do not change the socket to mode 666.

## Secret placeholders

From the repository, run locally on the VM:

```sh
sudo ./ops/provision-secrets.sh
```

Populate `/opt/arguspro/secrets/arguspro.env` and `supabase-ca.crt` directly on the VM. For profile `core`, populate `cloudflared.token` with a token for the protected **test** tunnel only; do not reuse the exposed old Windows tokens and do not attach the production hostname.

The required `arguspro.env` keys are documented in `supabase-connection.md`. The C++ processes read the mounted file directly, so `DATABASE_URL` does not appear in Docker environment metadata. Validate Compose only with `docker compose ... config --quiet`; do not print a resolved config into logs.
