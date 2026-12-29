import http.server, json, os, random, subprocess, sys, tempfile, threading, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import collect
import datetime as dt

NOW = dt.datetime.now(dt.timezone.utc)
rnd = random.Random(1)
IDS = [16000000 + i for i in range(20)]
GAMES = []
for n in range(3000):
    tags = [f'#P{i}' for i in rnd.sample(range(300), 6)]
    bs = rnd.sample(IDS, 6)
    GAMES.append((tags, bs, rnd.randrange(2), (NOW - dt.timedelta(seconds=n + 1)).strftime('%Y%m%dT%H%M%S.000Z')))


def entry(g, tag, **kw):
    tags, bs, win, t = g
    ps = [{'tag': a, 'name': 'secret name', 'brawler': {'id': b, 'trophies': kw.get('rank', 16)}} for a, b in zip(tags, bs)]
    res = 'victory' if (tags.index(tag) >= 3) == bool(win) else 'defeat'
    return {'battleTime': t, 'event': {'id': 15000010, 'mode': 'gemGrab', 'map': 'Gem Fort'},
            'battle': {'type': kw.get('type', 'soloRanked'), 'result': res, 'teams': [ps[:3], ps[3:]]}}


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        ok = self.headers['Authorization'] == 'Bearer good'
        if not ok: body = {'reason': 'accessDenied.invalidIp'}
        elif 'rankings' in self.path: body = {'items': [{'tag': f'#P{i}'} for i in range(5)]}
        else:
            tag = '#' + self.path.split('%23')[1].split('/')[0]
            body = {'items': [entry(g, tag) for g in GAMES if tag in g[0]]}
        self.send_response(200 if ok else 403); self.end_headers(); self.wfile.write(json.dumps(body).encode())


class T(unittest.TestCase):
    def test_filters(self):
        g, tag = GAMES[0], GAMES[0][0][4]
        self.assertEqual(collect.parse(entry(g, tag), tag)[2][2], g[2])
        self.assertIsNone(collect.parse(entry(g, tag, rank=10), tag))
        self.assertIsNone(collect.parse(entry(g, tag, type='ranked'), tag))
        self.assertIsNone(collect.parse({'event': {}}, tag))

    def test_whole_run(self):
        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, 'BS_API_BASE': f'http://127.0.0.1:{srv.server_port}', 'OUT': d + '/out', 'CACHE': d + '/cache', 'RPS': '2000', 'MINUTES': '1', 'no_proxy': '*'}
            run = lambda key, f='collect.py': subprocess.run([sys.executable, f'{ROOT}/{f}'], env={**env, 'BS_API_KEY': key}, capture_output=True, text=True)
            bad = run('bad')
            self.assertEqual(bad.returncode, 1); self.assertIn('invalidIp', bad.stderr)
            r = run('good'); self.assertEqual(r.returncode, 0, r.stderr)
            total = lambda: sum(json.load(open(f'{d}/out/days/{f}'))['games'] for f in os.listdir(d + '/out/days'))
            self.assertEqual(total(), 3000)                 # every game once, though six players report it
            self.assertEqual(run('good').returncode, 0)
            self.assertEqual(total(), 3000)                 # a second run adds nothing twice
            b = run('', 'build.py'); self.assertEqual(b.returncode, 0, b.stderr)
            text = ''.join(open(os.path.join(p, f)).read() for p, _, fs in os.walk(d + '/out') for f in fs)
            self.assertNotIn('#P', text); self.assertNotIn('secret', text)
            self.assertFalse(json.load(open(d + '/out/data.json'))['ready'])
        srv.shutdown()


if __name__ == '__main__':
    unittest.main()
