# Catalog website collection diagnosis

All production requests and acceptance probes run on GitHub-hosted Actions.
No connection to a DSNS internal network, local proxy, VPN, or local runner is
configured. Local files are used for code editing and inspection of downloaded
diagnostic artifacts only.

## Evidence from 2026-10-30

The diagnostic workflow requested the catalog URL and robots.txt for the same
twenty websites. Run: https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41032385946

| Sources | Observed cause | Handling |
| --- | --- | --- |
| 12 DSNS hosts | Both homepage and robots.txt returned HTTP 403 with a Cloudflare challenge or block page | Report `robots_challenge_required` and the actual HTTP status; requires an official accessible feed/API or site-owner permission for automated access |
| banki.ru | HTTP 200 contained a JavaScript cookie challenge, including on robots.txt | Report challenge; never interpret the response as an empty feed or an allow-all robots file |
| aviales.ru | TLS certificate verification failed: missing trusted issuer chain | Report `tls_certificate_error`; keep certificate verification enabled |
| fsb.ru | Connection timed out | Report `timeout`, rather than the ambiguous `network_error` |
| gtrkpskov.ru | Valid dated article rejected because canonical URL added `www` | Normalize the conventional alias to the catalog host; unrelated subdomains remain rejected |
| gorod24.online | Valid article timestamp was in its HTML header rather than Open Graph | Use only the observed article-header selector; preserve the raw timestamp when no timezone is supplied |
| aif.ru, bukvy.org, interaffairs.ru | Collection already succeeded | Retain the existing bounded collection path |

The previous label `robots_unavailable` concealed HTTP errors. It did not show
that DSNS was returning a security challenge rather than a robots exclusion rule.
Changing article selectors cannot repair a response that contains no article.

The repair adds per-request stage, URL, status/error and byte count to reports.
Trafilatura now uses a fresh per-document duplicate cache: a process-global cache
could silently discard a previously extracted article on repeated parsing.
Archive deduplication still uses canonical keys.
It does not solve challenges, rotate addresses, weaken TLS, or relabel Telegram
posts as website captures. Existing separately configured official channels
remain separate sources in the catalog and archive.

The `www` rule allows only the same hostname with or without the leading `www.`.
Every requested destination still passes public-address validation. Metadata
normalization does not trigger a request to the canonical URL. Gorod24 timestamps
without a timezone yield `published_at: null`, `published_at_raw`, and
`publication_timezone_unknown: true`; unrelated recommendation dates are ignored.

## Cloud acceptance result

Run https://github.com/cutebigmonkey-team/ArgusPRO/actions/runs/41034137725 passed
52 tests and the same 20-source probe in 31.6 seconds (probe wall time).
Direct collection improved from 3 to 5 sources and from 11 to 13 unique posts.
Gorod24 and GTRK Pskov now produce real dated-article records; the other three
previously working sources still succeed. The run preserved five Markdown posts.

The 15 remaining sources are not reported as repaired: 12 DSNS sites and Banki
return challenges, Aviales fails TLS validation, and FSB times out. The historically
published DSNS feed at https://dsns.gov.ua/ua/rss.xml also returned HTTP 403 from
GitHub Actions. No new accessible official DSNS API was verified. Restoring those
websites needs an accessible official feed/API or site-owner-authorized cloud
access. Existing public social channels are not substituted into website counts.
