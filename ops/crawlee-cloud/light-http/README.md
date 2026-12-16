# ARGUS light HTTP collectors (Oracle E2.1.Micro)

Target host: **x86_64, ~1 GiB RAM**, Ubuntu 20.04 Always Free `VM.Standard.E2.1.Micro`.

This is **not** the full Crawlee Cloud stack and **not** Chromium.

## What runs

| Unit | Role |
| --- | --- |
| `argus-light.service` | Python Apify-v2 subset + Cheerio-equivalent OG/HTML scrape |
| `caddy.service` | HTTPS via Let's Encrypt (needs OCI ingress 80/443) |
| `argus-cloudflared.service` | Temporary HTTPS via `*.trycloudflare.com` while OCI ports are closed |
| `argus-open-http.service` | Ensures local iptables ACCEPT for 80/443 before Oracle REJECT |
| `/swapfile` | 2 GiB swap, `vm.swappiness=10` |

## Platforms

`facebook`, `instagram`, `tiktok`, `vk`, `x`, `ok` (+ `threads`) anonymous public pages only.
Public comments extracted when present in HTML.

## Hostless wiring

Hostless remains Scheduler + sole Google Drive writer.

```
ARGUS_CRAWLEE_CLOUD_BASE_URL=https://<public>/v2
ARGUS_CRAWLEE_CLOUD_TOKEN=<token from /opt/argus-light/.token>
ARGUS_CLOUD_PROVIDERS=1
ARGUS_CLOUD_MODE=fallback
ARGUS_CLOUD_PLATFORMS=facebook,instagram,tiktok,vk,x,ok
ARGUS_CLOUD_ACTOR_*=argus-<platform>-public
```

Requires Hostless connector scope **`workers:write`**.

## Operator: open OCI ingress (stable HTTPS)

Console → Networking → VCN → Security List / NSG for the subnet:

- Ingress TCP **80** from `0.0.0.0/0`
- Ingress TCP **443** from `0.0.0.0/0`

Then Caddy domain `crawlee.92.6.180.244.sslip.io` becomes the durable URL and cloudflared can be disabled.
