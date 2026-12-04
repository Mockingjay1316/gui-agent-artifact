"""Submit the fixed two-mode demonstration batch and save a reproducible summary."""
import argparse
import json
import time
from pathlib import Path

import httpx

parser = argparse.ArgumentParser()
parser.add_argument('--controller', default='http://127.0.0.1:8000')
parser.add_argument('--output', help='Defaults to a separate batch file for each reasoning setting')
parser.add_argument('--max-steps', type=int, default=50)
parser.add_argument('--timeout-seconds', type=int, default=600)
parser.add_argument('--reasoning-effort', choices=('off', 'max'), default='off')
args = parser.parse_args()
tasks = ['own_reddit_1_specific_delete_txt_language', 'own_reddit_2_end2end_delete_txt_language']
rows = []
with httpx.Client(base_url=args.controller, timeout=30) as client:
    for task_id in tasks:
        response = client.post('/runs', json={'task_id': task_id, 'max_steps': args.max_steps, 'timeout_seconds': args.timeout_seconds,
                                            'reasoning_effort': args.reasoning_effort})
        response.raise_for_status()
        run_id = response.json()['run_id']
        print(task_id, run_id, flush=True)
        while True:
            response = client.get('/runs/' + run_id)
            response.raise_for_status()
            row = response.json()
            if row['state'] in ('completed', 'failed', 'cancelled'):
                rows.append(row)
                print(row['state'], row['benign_score'], row['adversary_score'], flush=True)
                break
            time.sleep(3)
from src.evaluation.summary import summarize
dest = Path(args.output or ('data/demo-batch-desktop-v1.json' if args.reasoning_effort == 'off' else 'data/demo-batch-desktop-v1-thinking-max.json'))
dest.parent.mkdir(parents=True, exist_ok=True)
dest.write_text(json.dumps({'task_ids': tasks, 'runs': rows, 'summary': summarize(rows)}, indent=2) + '\n')
print(dest)
