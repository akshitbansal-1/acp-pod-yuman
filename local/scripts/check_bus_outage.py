"""P3 acceptance probe. Mutations go through the context-pinned lab scripts."""
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

OUT = Path('local/out')
K = ['kubectl', '--context', 'kind-ops-lab', '-n', 'ops']


def request(url, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as r:
        return r.code, r.read().decode()


def wait(fn, description, seconds=240):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(5)
    raise AssertionError('timeout: ' + description)


def counters():
    code, body = request('http://localhost:9093/metrics')
    assert code == 200
    def value(name):
        return sum(float(v) for labels, v in re.findall(
            '^' + name + r'\{([^}]*)\} (\S+)$', body, re.M)
            if 'integration="webhook"' in labels)
    return {'attempts': value('alertmanager_notification_requests_total'),
            'failed': value('alertmanager_notification_requests_failed_total')}


def incidents():
    code = """import json,os,sys,psycopg
c=psycopg.connect(os.environ['OPS_DATABASE_URL'])
q="SELECT id,status FROM incidents WHERE alert->'labels'->>'pod'=%s"
print(json.dumps(c.execute(q,(sys.argv[1],)).fetchall()))
"""
    return json.loads(subprocess.check_output(
        K + ['exec', 'deploy/ops-worker', '--', 'python', '-c', code, marker], text=True))


def retry_ack():
    logs = subprocess.check_output(K + ['logs', 'deploy/ops-capture',
        '--since-time=' + result['started_at']], text=True)
    return next((line for line in logs.splitlines() if am_ip + ':' in line and
                 '"POST /hooks/alertmanager HTTP/1.1" 202' in line), None)


marker = 'p3-outage-' + uuid.uuid4().hex[:12]
now = datetime.now(UTC).replace(microsecond=0)
am_ip = subprocess.check_output(['kubectl', '--context', 'kind-ops-lab', '-n', 'monitoring',
    'get', 'pods', '-l', 'app.kubernetes.io/name=alertmanager',
    '-o', 'jsonpath={.items[0].status.podIP}'], text=True)
alert = {'labels': {'alertname': 'AdserverPodRestarting', 'severity': 'critical',
                   'namespace': 'adserver', 'service': 'dummy-adserver', 'pod': marker},
         'annotations': {'summary': 'P3 broker outage acceptance probe'},
         'startsAt': now.isoformat().replace('+00:00', 'Z'),
         'endsAt': (now + timedelta(minutes=15)).isoformat().replace('+00:00', 'Z')}
result = {'marker': marker, 'before': counters(),
          'started_at': datetime.now(UTC).isoformat().replace('+00:00', 'Z')}
posted = False
try:
    try:
        subprocess.run(['bash', 'local/scripts/bus_outage.sh', 'down'], check=True)
        assert request('http://localhost:9093/api/v2/alerts', [alert])[0] == 200
        posted = True
        def upstream_alert():
            code, body = request('http://localhost:9093/api/v2/alerts')
            assert code == 200
            return next((a for a in json.loads(body) if a['labels'].get('pod') == marker), None)
        actual = wait(upstream_alert, 'upstream alert visible', 30)
        fixture = {'version': '4', 'status': 'firing', 'receiver': 'ops-copilot',
                   'alerts': [{**{key: actual[key] for key in
                               ('labels', 'annotations', 'startsAt', 'endsAt', 'fingerprint')},
                               'status': 'firing'}]}
        (OUT / 'p3-outage-fixture.json').write_text(json.dumps(fixture, indent=2))
        started = time.monotonic()
        status, _ = request('http://localhost:8082/hooks/alertmanager', fixture)
        result.update(capture_status=status, response_seconds=time.monotonic() - started,
                      fingerprint=actual['fingerprint'])
        print('capture', status, 'after', round(result['response_seconds'], 2),
              'seconds', flush=True)
        assert status == 503
        wait(lambda: counters()['failed'] > result['before']['failed'],
             'Alertmanager attempted delivery while broker down', 120)
        result['during'] = counters()
        print('Alertmanager failed request observed', result['during'], flush=True)
    finally:
        subprocess.run(['bash', 'local/scripts/bus_outage.sh', 'up'], check=True)
    wait(lambda: request('http://localhost:8082/readyz')[0] == 200, 'capture ready')
    rows = wait(incidents, 'incident after broker recovery')
    assert len(rows) == 1, rows
    wait(lambda: counters()['attempts'] - counters()['failed'] >
         result['before']['attempts'] - result['before']['failed'],
         'successful Alertmanager retry')
    result['retry_ack'] = wait(retry_ack, 'capture 202 from Alertmanager pod')
    result['after'] = counters()
    result['incidents'] = incidents()
    assert len(result['incidents']) == 1
    print('retry delivered; exactly one incident', result['incidents'], flush=True)
finally:
    if posted:
        alert['endsAt'] = datetime.now(UTC).isoformat().replace('+00:00', 'Z')
        assert request('http://localhost:9093/api/v2/alerts', [alert])[0] == 200
        wait(lambda: (rows := incidents()) and all(r[1] == 'resolved' for r in rows),
             'synthetic alert resolved')
    result['final_incidents'] = incidents()
    (OUT / 'p3-outage-result.json').write_text(json.dumps(result, indent=2))
print('PASS broker outage and retry; synthetic alert resolved', flush=True)
