# Secrets cutover

Use `/opt/arguspro/secrets/` (directory mode 700, files mode 600, owned by `arguspro`). Compose mounts `arguspro.env`, the CA, and `cloudflared.token` read-only; C++ parses the file directly and cloudflared uses `--token-file`, keeping secret values out of Docker environment metadata. Never print secret files or resolved configuration in shared logs.

Rotate after controlled cutover, with user approval:

- all old Cloudflare tunnel tokens (old PowerShell scripts exposed them in process arguments);
- Supabase database password if it appeared in scripts, process lists or shell history;
- Facebook, Instagram, Threads, TikTok, X, VK, OK and other browser cookies/session profiles;
- YouTube, Telegram, VK, Reddit, Cloudflare D1/Wrangler and other platform/API tokens;
- OpenAI/AI/search credentials even though those services are not moving, if the old PC is being decommissioned.

Do not copy old `.env` files wholesale. Build a minimal per-service secret inventory, provision through an approved channel, verify, rotate, and then securely retire obsolete copies. Health endpoints and structured logs expose only generic failure categories.
