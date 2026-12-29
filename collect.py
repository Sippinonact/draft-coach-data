"""Collect Mythic+ Ranked games from the Brawl Stars API into daily totals.

Published (OUT):  days/<date>.json   per-map and per-mode totals
                  games/<date>.json  a random sample of whole games, no player tags
Private (CACHE):  pool.json          player tags to visit and games already counted.
                  It lives in the Actions cache, never in the repository.
"""
import concurrent.futures as cf, datetime as dt, hashlib, json, os, random, sys, threading, time
import urllib.error, urllib.parse, urllib.request

BASE = os.environ.get('BS_API_BASE', 'https://bsproxy.royaleapi.dev/v1').rstrip('/')
KEY = os.environ.get('BS_API_KEY', '').strip()
OUT, CACHE = os.environ.get('OUT', 'out'), os.environ.get('CACHE', 'cache')
MINUTES = float(os.environ.get('MINUTES', '40'))
RPS = float(os.environ.get('RPS', '15'))
MIN_RANK = 13            # 13-15 Mythic, 16-18 Legendary, 19+ Masters
KEEP_DAYS, SAMPLE, POOL_CAP = 14, 40000, 60000
SEEDS = ['global', 'US', 'BR', 'MX', 'DE', 'FR', 'ES', 'IT', 'PL', 'TR', 'JP', 'KR', 'CA', 'GB', 'AR', 'PH']
MODES = {'gemGrab', 'bounty', 'heist', 'brawlBall', 'hotZone', 'knockout'}
FIELDS = ['time', 'mapId', 'winner', 't0a', 't0b', 't0c', 't1a', 't1b', 't1c', 'owner', 'r0a', 'r0b', 'r0c', 'r1a', 'r1b', 'r1c']


class Stop(Exception):
    """The API refused the key; trying again cannot help."""


class Api:
    def __init__(self):
        self.lock, self.next, self.calls, self.fails = threading.Lock(), 0.0, 0, 0

    def get(self, path):
        for attempt in range(4):
            with self.lock:
                wait = max(0, self.next - time.time())
                self.next = max(self.next, time.time()) + 1 / RPS
                self.calls += 1
            time.sleep(wait)
            req = urllib.request.Request(BASE + path, headers={'Authorization': 'Bearer ' + KEY, 'User-Agent': 'draft-coach-data'})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    try:
                        why = str(json.load(e).get('reason', ''))[:80]
                    except Exception:
                        why = ''
                    raise Stop(f'The API refused the key (HTTP {e.code} {why}). Check the BS_API_KEY secret and that the key allows IP 45.79.218.79.')
                if e.code == 404:
                    return None
                if e.code == 429:
                    with self.lock:
                        self.next = max(self.next, time.time() + 5 * (attempt + 1))
            except (OSError, ValueError):
                pass
            time.sleep(1 + attempt)
        with self.lock:
            self.fails += 1
        return None


def parse(item, owner):
    """One battle log entry -> (id, date, row, map name, mode, tags), or None if it is not a game we count."""
    try:
        b, ev = item['battle'], item['event']
        if b.get('type') != 'soloRanked' or b.get('result') not in ('victory', 'defeat'):
            return None
        teams = b['teams']
        if len(teams) != 2 or any(len(t) != 3 for t in teams):
            return None
        mode, name = ev.get('mode') or b.get('mode'), ev.get('map')
        if mode not in MODES or not name or not ev.get('id'):
            return None
        ps = teams[0] + teams[1]
        tags = [p['tag'] for p in ps]
        ranks = [int(p['brawler']['trophies']) for p in ps]
        if owner not in tags or sum(ranks) / 6 < MIN_RANK:
            return None
        me = tags.index(owner)
        side = 0 if me < 3 else 1
        winner = side if b['result'] == 'victory' else 1 - side
        t = dt.datetime.strptime(item['battleTime'], '%Y%m%dT%H%M%S.%fZ').replace(tzinfo=dt.timezone.utc)
        gid = hashlib.sha1((item['battleTime'] + ''.join(sorted(tags))).encode()).hexdigest()[:14]
        row = [int(t.timestamp()), int(ev['id']), winner] + [int(p['brawler']['id']) for p in ps] + [me] + ranks
        return gid, t.date().isoformat(), row, name, mode, tags
    except (KeyError, TypeError, ValueError):
        return None


def add(box, k, won):
    c = box.setdefault(k, [0, 0])
    c[0] += 1
    c[1] += won


def count(day, row, name, mode):
    """Add one game to a day's totals."""
    win, teams = row[2], (row[3:6], row[6:9])
    day['games'] += 1
    mp = day['maps'].setdefault(str(row[1]), {'name': name, 'mode': mode, 'games': 0, 'brawlers': {}})
    md = day['modes'].setdefault(mode, {'games': 0, 'brawlers': {}, 'vs': {}, 'with': {}})
    mp['games'] += 1
    md['games'] += 1
    for s, team in enumerate(teams):
        won = int(s == win)
        for i, a in enumerate(team):
            add(mp['brawlers'], str(a), won)
            add(md['brawlers'], str(a), won)
            for c in team[i + 1:]:
                add(md['with'], f'{min(a, c)}-{max(a, c)}', won)
    for a in teams[0]:
        for c in teams[1]:
            if a != c:
                add(md['vs'], f'{min(a, c)}-{max(a, c)}', int(win == (0 if a < c else 1)))


def read(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.tmp', 'w') as f:
        json.dump(data, f, separators=(',', ':'))
    os.replace(path + '.tmp', path)


def main():
    if not KEY:
        sys.exit('No API key. Add a repository secret named BS_API_KEY.')
    api, start = Api(), time.time()
    end = start + MINUTES * 60
    st = read(f'{CACHE}/pool.json', {'pool': {}, 'seen': {}})
    pool, seen = st['pool'], st['seen']          # tag -> [last visit, ranked games found then]; game id -> date
    today = dt.datetime.now(dt.timezone.utc).date()
    oldest = (today - dt.timedelta(days=KEEP_DAYS - 1)).isoformat()
    seen = {g: d for g, d in seen.items() if d >= oldest}
    days, samples, new = {}, {}, 0

    if st.get('seeded') != today.isoformat():
        for c in SEEDS:
            for p in (api.get(f'/rankings/{c}/players?limit=200') or {}).get('items', []):
                pool.setdefault(p['tag'], [0, 1])
        if pool:
            st['seeded'] = today.isoformat()
    if not pool:
        sys.exit('The API gave no players to start from. Try again later.')

    def visit(tag):
        return tag, api.get('/players/' + urllib.parse.quote(tag, safe='') + '/battlelog')

    try:
        with cf.ThreadPoolExecutor(16) as ex:
            while time.time() < end:
                now = time.time()
                due = [t for t, (v, n) in pool.items() if now - v > (2 if n else 48) * 3600]
                # players who had Ranked games last time first, then the longest unvisited
                due.sort(key=lambda t: (-min(pool[t][1], 6), pool[t][0]))
                if not due:
                    break
                for tag, log in ex.map(visit, due[:240]):
                    found = 0
                    for it in (log or {}).get('items', []):
                        g = parse(it, tag)
                        if not g:
                            continue
                        found += 1
                        gid, date, row, name, mode, tags = g
                        if gid in seen or not oldest <= date <= today.isoformat():
                            continue
                        seen[gid] = date
                        new += 1
                        if date not in days:
                            days[date] = read(f'{OUT}/days/{date}.json', {'date': date, 'games': 0, 'maps': {}, 'modes': {}})
                            samples[date] = read(f'{OUT}/games/{date}.json', {'date': date, 'seen': 0, 'fields': FIELDS, 'games': []})
                        count(days[date], row, name, mode)
                        s = samples[date]
                        s['seen'] += 1
                        if len(s['games']) < SAMPLE:
                            s['games'].append(row)
                        elif (j := random.randrange(s['seen'])) < SAMPLE:
                            s['games'][j] = row
                        for t in tags:
                            pool.setdefault(t, [0, 3])
                    pool[tag] = [int(time.time()), found]
    except Stop as e:
        sys.exit(str(e))

    if len(pool) > POOL_CAP:
        pool = dict(sorted(pool.items(), key=lambda x: (-(x[1][1] > 0), -x[1][0]))[:POOL_CAP])
    for d in days:
        write(f'{OUT}/days/{d}.json', days[d])
        write(f'{OUT}/games/{d}.json', samples[d])
    for k in ('days', 'games'):
        if os.path.isdir(f'{OUT}/{k}'):
            for f in os.listdir(f'{OUT}/{k}'):
                if f[:10] < oldest:
                    os.remove(f'{OUT}/{k}/{f}')
    write(f'{CACHE}/pool.json', {'pool': pool, 'seen': seen, 'seeded': st.get('seeded')})
    print(f'{new:,} new games, {api.calls:,} calls, {api.fails} failed, {len(pool):,} players known, {(time.time() - start) / 60:.1f} min')
    if api.calls > 500 and not new:
        sys.exit('Many battle logs read but no new Ranked games. The API format may have changed.')


if __name__ == '__main__':
    main()
