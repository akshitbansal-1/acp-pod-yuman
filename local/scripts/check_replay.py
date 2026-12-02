"""P3 acceptance: rewind changes, drain replay, compare retained business state."""
import json
import subprocess
import time
from pathlib import Path

K = ['kubectl', '--context', 'kind-ops-lab', '-n', 'ops']


def counts():
    code = """import json,os,psycopg
c=psycopg.connect(os.environ['OPS_DATABASE_URL'])
tables=('runs','incidents','events','changes')
print(json.dumps({t:c.execute('SELECT count(*) FROM '+t).fetchone()[0] for t in tables}))
"""
    return json.loads(subprocess.check_output(
        K + ['exec', 'deploy/ops-worker', '--', 'python', '-c', code], text=True))


def group():
    return json.loads(subprocess.check_output(K + ['exec', 'redpanda-0', '--', 'rpk',
        'group', 'describe', 'ops-worker-changes', '--format=json'], text=True))[0]


result = {'before': counts(), 'before_group': group()}
print('before', result['before'], flush=True)
subprocess.run(['bash', 'local/scripts/replay_changes.sh'], check=True)
deadline = time.monotonic() + 90
while True:
    current = group()
    if current['total_lag'] == 0 and current['members'] == 2 and current['state'] == 'Stable':
        break
    assert time.monotonic() < deadline, current
    time.sleep(2)
result.update(after=counts(), after_group=current)
Path('local/out/p3-replay-result.json').write_text(json.dumps(result, indent=2))
print('after', result['after'], 'lag', current['total_lag'], flush=True)
assert result['before'] == result['after'], result
print('PASS replay: no new runs, incidents, events or changes', flush=True)
