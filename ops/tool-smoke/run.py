"""Bounded, GitHub-only acceptance probes. Never run a collector on the user's PC."""
import csv
import datetime as dt
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / 'build-tool-smoke'
VERSIONS = {'yt-dlp': '2026.10.26', 'archivebox': '0.9.77', 'sherlock': '0.16.2'}
PACKAGES = {'yt-dlp': 'yt-dlp', 'archivebox': 'archivebox', 'sherlock': 'sherlock-project'}
MDN = 'https://developer.mozilla.org/en-US/docs/Web/Media/Guides/Audio_and_video_delivery/Adding_captions_and_subtitles_to_HTML5_video'
ASSETS = 'https://mdn.github.io/shared-assets/'
MAX_OUTPUT = 256 * 1024**2


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def size(path):
    return sum(p.stat().st_size for p in path.rglob('*') if p.is_file() and not p.is_symlink())


def measured(command, name, report_dir, cwd, timeout, watched=None, env=None):
    """GNU time reports child CPU and max individual-process RSS, not aggregate RAM."""
    timing = report_dir / (name + '.time')
    started = time.monotonic()
    reason = None
    with (report_dir / (name + '.log')).open('wb') as log:
        process = subprocess.Popen(
            ['/usr/bin/time', '-o', str(timing), '-f',
             'wall_seconds=%e\nuser_seconds=%U\nsystem_seconds=%S\nmax_process_rss_kib=%M', *command],
            cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True)
        while process.poll() is None:
            if time.monotonic() - started > timeout:
                reason = 'timeout'
            elif watched and size(watched) > MAX_OUTPUT:
                reason = 'output_limit'
            if reason:
                os.killpg(process.pid, signal.SIGKILL)
                break
            time.sleep(0.25)
        code = process.wait()
    metrics = {'exit_code': code, 'wall_seconds': round(time.monotonic() - started, 3),
               'limit_reason': reason, 'timeout_seconds': timeout}
    if timing.exists():
        for line in timing.read_text().splitlines():
            if '=' in line:
                key, value = line.split('=', 1)
                metrics[key] = float(value)
    write_json(report_dir / (name + '.json'), metrics)
    if code or reason:
        raise RuntimeError(f'{name}: exit={code}, reason={reason}; see {name}.log')
    return metrics


def video(binary, output, report, env):
    # Explicit public media manifest tests downloads + subtitles independently of
    # platform extraction and anti-bot behaviour. It is NOT a YouTube/VK test.
    source = {'id': 'mdn-sintel-short', 'title': 'Sintel excerpt (MDN demo)',
              'webpage_url': MDN, 'url': ASSETS + 'videos/sintel-short.mp4', 'ext': 'mp4',
              'extractor': 'generic', 'extractor_key': 'Generic',
              'subtitles': {'en': [{'url': ASSETS + 'misc/sintel-en.vtt', 'ext': 'vtt'}]}}
    write_json(output / 'input.info.json', source)
    measured([str(binary), '--ignore-config', '--load-info-json', str(output / 'input.info.json'),
              '--no-playlist', '--write-subs', '--sub-langs', 'en', '--sub-format', 'vtt',
              '--write-info-json', '--max-filesize', '50M', '--limit-rate', '2M',
              '--socket-timeout', '20', '--retries', '2', '--no-progress',
              '-o', str(output / 'sintel.%(ext)s')], 'capture', report, output, 180, output, env)
    movie = output / 'sintel.mp4'
    subtitle = output / 'sintel.en.vtt'
    if not movie.is_file() or not subtitle.is_file():
        raise ValueError('Video or English subtitles missing')
    vtt = subtitle.read_text(encoding='utf-8-sig')
    cues = len(re.findall(r'\d{2}:\d{2}[.,]\d{3}\s+-->\s+', vtt))
    if not vtt.startswith('WEBVTT') or cues < 1:
        raise ValueError('Invalid or empty WebVTT subtitles')
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_format', '-show_streams',
                            '-of', 'json', str(movie)], check=True, capture_output=True, timeout=30)
    metadata = json.loads(probe.stdout)
    if not any(s['codec_type'] == 'video' for s in metadata['streams']):
        raise ValueError('Downloaded file contains no video stream')
    measured(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(movie), '-f', 'null', '-'],
             'decode-check', report, output, 90, env=env)
    write_json(output / 'ffprobe.json', metadata)
    return {'source_url': MDN, 'kind': 'public_video_demo', 'subtitle_cues': cues,
            'duration_seconds': float(metadata['format']['duration']),
            'scope': 'Fixed public media manifest; no platform extractor or geoblock test',
            'attribution': 'Sintel, Blender Foundation; excerpt/subtitles published by MDN'}


def archive(binary, output, report, env):
    collection = ROOT / 'work' / 'archivebox'
    collection.mkdir(parents=True, exist_ok=True)
    env = {**env, 'CHECK_SSL_VALIDITY': 'True', 'WGET_TIMEOUT': '25',
           'WGET_ARGS_EXTRA': '["--quota=20m","--max-redirect=5"]', 'TIMEOUT': '40'}
    measured([str(binary), 'init'], 'init', report, collection, 180, collection, env)
    measured([str(binary), 'add', '--depth=0', '--max-urls=1', '--plugins=wget',
              '--crawl-timeout=90', '--crawl-max-size=25mb', '--snapshot-max-size=25mb',
              'https://example.com/'], 'capture', report, collection, 240, collection, env)
    # Export only actual wget output: no internal DB, credentials, personas or caches.
    import shutil
    matches = []
    for p in collection.rglob('*'):
        if p.is_file() and not p.is_symlink() and 'wget' in p.relative_to(collection).parts:
            relative = p.relative_to(collection)
            target = output / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, target)
            if p.suffix == '.html' and b'Example Domain' in p.read_bytes() and b'<html' in p.read_bytes().lower():
                matches.append(relative.as_posix())
    if not matches:
        raise ValueError('ArchiveBox produced no verified Example Domain HTML capture')
    return {'source_url': 'https://example.com/', 'kind': 'archived_page_demo',
            'verified_html': matches, 'scope': 'One static page, wget plugin; no browser/JS capture',
            'collection_bytes': size(collection)}


def sherlock(binary, output, report, env):
    sites = ['GitHub', 'GitLab', 'Reddit']
    command = [str(binary), 'octocat', '--local', '--timeout', '15', '--no-color', '--csv', '--print-all',
               '--folderoutput', str(output)]
    for site in sites:
        command += ['--site', site]
    measured(command, 'capture', report, output, 90, output, env)
    with (output / 'octocat.csv').open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    if len(rows) != len(sites) or {row['name'] for row in rows} != set(sites):
        raise ValueError('Sherlock did not report all three requested sites: ' + str([row['name'] for row in rows]))
    candidates = [{'username': row['username'], 'site': row['name'], 'url': row['url_user'],
                   'detection': row['exists'], 'http_status': row['http_status'],
                   'review_status': 'unreviewed', 'identity_confirmed': False, 'active_source': False}
                  for row in rows if row['exists'] == 'Claimed' and row['http_status'] == '200']
    if not any(row['site'] == 'GitHub' for row in candidates):
        raise ValueError('Positive control github.com/octocat was not detected')
    write_json(output / 'candidates.json', candidates)
    return {'source_url': 'https://github.com/octocat', 'kind': 'source_candidate_demo',
            'queried_sites': sites, 'candidate_count': len(candidates),
            'site_statuses': {row['name']: row['exists'] for row in rows},
            'scope': 'Username matches only; review required before adding sources'}


def main(tool):
    if os.environ.get('GITHUB_ACTIONS') != 'true' or sys.platform != 'linux':
        raise SystemExit('Collectors are restricted to Linux GitHub Actions; no local scraping.')
    report = ROOT / 'reports' / tool
    output = ROOT / 'evidence' / tool
    report.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    result = {'tool': tool, 'version': VERSIONS[tool], 'status': 'failed',
              'observed_at': dt.datetime.now(dt.timezone.utc).isoformat(),
              'run_url': f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}",
              'metrics_note': 'GNU time: child CPU; maximum individual-process RSS, not aggregate memory. Capture excludes install/init/validation.',
              'output_limit_bytes': MAX_OUTPUT}
    try:
        venv = ROOT / 'venvs' / tool
        subprocess.run([sys.executable, '-m', 'venv', str(venv)], check=True, timeout=60)
        python = venv / 'bin' / 'python'
        env = {**os.environ, 'PATH': str(venv / 'bin') + os.pathsep + os.environ['PATH'],
               'PYTHONUNBUFFERED': '1', 'NO_COLOR': '1'}
        measured([str(python), '-m', 'pip', 'install', '--disable-pip-version-check',
                  '--no-cache-dir', PACKAGES[tool] + '==' + VERSIONS[tool]],
                 'install', report, REPO, 600, env=env)
        freeze = subprocess.run([str(python), '-m', 'pip', 'freeze'], check=True, capture_output=True, timeout=30)
        (report / 'dependencies.txt').write_bytes(freeze.stdout)
        result['installed_venv_bytes'] = size(venv)
        binary = venv / 'bin' / ('sherlock' if tool == 'sherlock' else tool)
        result['validation'] = {'yt-dlp': video, 'archivebox': archive, 'sherlock': sherlock}[tool](binary, output, report, env)
        result['status'] = 'passed'
    except Exception as error:
        result['error'] = str(error)
    result['output_bytes'] = size(output)
    result['output_files'] = sum(1 for p in output.rglob('*') if p.is_file())
    for stage in ('install', 'init', 'capture', 'decode-check'):
        path = report / (stage + '.json')
        if path.exists():
            result[stage] = json.loads(path.read_text())
    write_json(report / 'result.json', result)
    print(json.dumps(result, indent=2))
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
        f.write(f"### {tool} {result['status']}\n\n```json\n{json.dumps(result, indent=2)}\n```\n")
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
