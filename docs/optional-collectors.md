# Optional collectors: public acceptance tests

Run **Verify optional collectors on public examples** in GitHub Actions
(`tool-smoke.yml`). It runs sequentially: yt-dlp, ArchiveBox, Sherlock.
No schedule, local scraping, SSH service or background PC agent is installed.
The runner refuses to collect outside Linux GitHub Actions.

## Scope and acceptance criteria

| Tool | Fixed public example | Required result | Limit |
| --- | --- | --- | --- |
| yt-dlp 2026.10.26 | MDN's short Sintel clip, English WebVTT | Video stream found by ffprobe, full ffmpeg decode, nonempty VTT cues | 50 MiB video, 2 MiB/s, 180 seconds |
| ArchiveBox 0.9.77 | https://example.com/ | Archived HTML contains Example Domain | wget only, depth 0, one URL, 25 MB crawl, 90-second crawl / 240-second process |
| Sherlock 0.16.2 | octocat on GitHub, GitLab, Reddit | CSV reports all three; positive GitHub control found | 15 seconds per site, 90 seconds total |

yt-dlp uses a fixed `--load-info-json` manifest with public MDN media URLs.
This verifies video/subtitle download and integrity; it does **not** test a
YouTube/VK extractor, account access or geographic restrictions. MDN attributes
the Sintel excerpt to Blender Foundation. No video is uploaded to the source repository.

ArchiveBox captures a static page using wget. Browser rendering, screenshots,
login sessions and complex JavaScript sites are not part of this baseline.
Only wget capture files are exported, not ArchiveBox's database, configuration,
personas or browser profiles. The temporary collection is discarded with the runner.

Sherlock uses its bundled site definitions (`--local`) and `--print-all` to retain
negative and uncertain responses in the CSV. A `Claimed` result with
HTTP 200 becomes an **unreviewed candidate**. It is not proof of identity and
does not activate an Argus source. Unknown/WAF results stay in the CSV/report;
they must not be interpreted as an absent account. Third-party site behaviour
can cause false positives or false negatives.

## Resource accounting

Each stage records wall seconds, user/system CPU seconds and maximum
individual-process RSS in KiB using GNU time. This is **not aggregate process-tree
RAM**. Installation, ArchiveBox initialization and video decode validation are
separate from capture metrics. The report includes installed virtualenv size,
output size and file count. Dependencies are recorded with `pip freeze`; top-level
versions are pinned, transitive dependencies are not yet locked.

Output/collection directories are polled every 250 ms with a 256 MiB stop
threshold. This is a soft limit, not a filesystem quota. Per-command timeout kills
the process group. The workflow also has a 25-minute limit. No cookies, account
tokens or collection secrets are passed to tools; checkout credentials are not
persisted. GitHub's total job duration includes setup/upload overhead and is not
the same as capture time. Monetary cost is not estimated from these measurements.

## Artifacts and local import

Artifacts expire after 7 days:

- `argus-tool-test-evidence`: capture files, dependency lists, logs and reports,
  including failures.
- `argus-tool-test-package`: one `package.zip`, published only when all probes
  pass. Contains 3 clearly labelled demo records, hashes and original filenames.
  `sample=true` requires explicit import opt-in, even though the captures are real.

For an intentional import into the working local archive:

```powershell
& D:\argusDB\tools\python\python.exe D:\argusDB\app\storage.py --root D:\argusDB receive --workflow tool-smoke.yml --artifact argus-tool-test-package --allow-sample
```

This runs once and exits. It only downloads the GitHub artifact, validates its
digest/manifest, writes metadata to localhost PostgreSQL and content-addressed
files to `D:\argusDB\media`. It never visits the original sites on the PC.
Repeated imports are idempotent by package ID, canonical key and file SHA-256.
The normal `Receive-From-GitHub.cmd` remains configured for production packages,
so public demonstrations cannot be imported accidentally.

These probes/export adapters do not yet integrate with the public Pages demo's
source management or connect its frontend to local PostgreSQL.

Sources: [yt-dlp](https://github.com/yt-dlp/yt-dlp),
[ArchiveBox CLI](https://github.com/ArchiveBox/ArchiveBox/tree/v0.9.77/archivebox/cli),
[Sherlock](https://github.com/sherlock-project/sherlock),
[MDN video and subtitles](https://developer.mozilla.org/en-US/docs/Web/Media/Guides/Audio_and_video_delivery/Adding_captions_and_subtitles_to_HTML5_video).
