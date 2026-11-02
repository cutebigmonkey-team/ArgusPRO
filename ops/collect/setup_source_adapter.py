"""Check out a single pinned executable dependency on a disposable runner."""
import json
import os
from pathlib import Path
import sys

from setup_social import checkout


if __name__ == '__main__':
    if os.getenv('GITHUB_ACTIONS') != 'true' or os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise SystemExit('Requires a GitHub-hosted runner')
    tool, = sys.argv[1:]
    if tool not in ('pravaha', 'threads-cli', 'scrapedog-cobalt'):
        raise SystemExit('Unknown tool')
    root = Path('.social-tools')
    root.mkdir(exist_ok=True)
    pins = json.loads(Path(__file__).with_name('source-adapters.json').read_text())
    checkout(root, {tool: pins[tool]})
    if tool == 'pravaha':
        # JSON is a supported YAML subset. The upstream service expects both stores.
        services = {
            'db': {'image': 'postgres:16-alpine', 'environment': {'POSTGRES_DB': 'pravaha',
                   'POSTGRES_USER': 'pravaha', 'POSTGRES_PASSWORD': 'pravaha'},
                   'healthcheck': {'test': ['CMD', 'pg_isready', '-U', 'pravaha'], 'interval': '2s', 'retries': 20}},
            'redis': {'image': 'redis:7-alpine', 'healthcheck': {'test': ['CMD', 'redis-cli', 'ping'],
                      'interval': '2s', 'retries': 20}},
            'api': {'build': './api', 'ports': ['127.0.0.1:4000:4000'], 'environment': {'PORT': '4000',
                    'HOST':'0.0.0.0', 'DATABASE_URL':'postgres://pravaha:pravaha@db:5432/pravaha',
                    'REDIS_URL':'redis://redis:6379'}, 'depends_on':
                    {name:{'condition':'service_healthy'} for name in ('db','redis')}}
        }
        (root/tool/'argus-compose.yml').write_text(json.dumps({'services': services}))
