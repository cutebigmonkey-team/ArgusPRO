"""Observe both production lanes independently; failure to observe is an error."""
from datetime import datetime, timedelta, timezone
import json
import os
import urllib.request


LANES = ('feeds', 'platforms')


def healthy_lanes(jobs):
    healthy = set()
    for lane in LANES:
        for caller in ('incremental', 'catch_up'):
            prefix = f'{caller} / {lane} / '
            rows = {job['name'][len(prefix):]: job.get('conclusion')
                    for job in jobs if job['name'].startswith(prefix)}
            if rows.get('publish') == 'success':
                healthy.add(lane)
            # A successful plan with no due sources is a working scheduler tick.
            elif rows.get('plan') == 'success' and rows.get('collect') == 'skipped':
                healthy.add(lane)
    # Compatibility with the previous unsplit production workflow.
    if not any(any(f'/ {lane} /' in job['name'] for lane in LANES) for job in jobs):
        if any(job['name'] in ('incremental / publish', 'catch_up / publish') and job.get('conclusion') == 'success'
               for job in jobs):
            healthy.update(LANES)
    return healthy


def inspect_runs(runs, get_jobs, now, current_run=None):
    cutoff = now - timedelta(minutes=15)
    healthy = set()
    for run in runs:
        if str(run['id']) == str(current_run):
            continue
        # Only the scheduled incremental tick proves automatic polling works.
        if run.get('event') != 'schedule':
            continue
        created = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00'))
        if not cutoff <= created <= now:
            continue
        healthy.update(healthy_lanes(get_jobs(run['id'])))
        if healthy == set(LANES):
            break
    return {'overdue': healthy != set(LANES), 'healthy_lanes': sorted(healthy),
            'overdue_lanes': sorted(set(LANES) - healthy), 'checked_at': now.isoformat()}


def main():
    repository = os.environ['GITHUB_REPOSITORY']
    token = os.environ['GH_TOKEN']
    def get(path):
        request = urllib.request.Request(f'https://api.github.com/repos/{repository}/{path}',
            headers={'Authorization': f'Bearer {token}', 'Accept':'application/vnd.github+json',
                     'X-GitHub-Api-Version':'2022-11-28'})
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    now = datetime.now(timezone.utc)
    since = (now - timedelta(minutes=15)).strftime('%Y-%m-%dT%H:%M:%SZ')
    runs = get('actions/workflows/all-social-posts.yml/runs?per_page=100&created=%3E%3D'+since)['workflow_runs']
    result = inspect_runs(runs, lambda run_id: get(f'actions/runs/{run_id}/jobs?per_page=100')['jobs'],
                          now, os.environ.get('GITHUB_RUN_ID'))
    print(json.dumps(result))
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write(f"overdue={str(result['overdue']).lower()}\n")
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
        summary.write('Collection scheduler check: ' + json.dumps(result) + '\n')


if __name__ == '__main__':
    main()
