"""Isolated, bounded anonymous Instaloader probe; used only by cloud build QA."""
import json
from pathlib import Path
import sys
from runtime_policy import require_cloud
from python_social_worker import instagram, classify

if __name__=='__main__':
    require_cloud()
    try:
        rows=instagram(sys.argv[1],5)
        result={'status':'ok' if rows else 'unverified_posts','rows':rows}
    except Exception as exc:result={'status':classify(exc),'rows':[],'error_type':type(exc).__name__}
    Path(sys.argv[2]).write_text(json.dumps(result))
