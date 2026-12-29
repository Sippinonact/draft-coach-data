"""Turn daily totals into data.json, the win rate tables the draft coach page loads."""
import base64, glob, json, os
import numpy as np

OUT = os.environ.get('OUT', 'out')
MODES = ['gemGrab', 'bounty', 'heist', 'brawlBall', 'hotZone', 'knockout']
K = dict(all=200, mode=200, map=1000, vs=1000, vs_mode=600, pair=2500)   # how many games before a number is trusted
WEIGHTS = [.914, .828, .43]                                             # used until there are enough days to fit our own
MIN_GAMES = 100000                                                      # the page keeps its old stats below this
logit = lambda p: np.log(p / (1 - p))
sig = lambda x: 1 / (1 + np.exp(-x))


def load(p):
    with open(p) as f:
        return json.load(f)


def roster(days):
    known = {int(k): v for k, v in load(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'brawlers.json')).items()}
    for d in days:
        for m in d['modes'].values():
            for b in m['brawlers']:
                known.setdefault(int(b), [f'Brawler {b}', 'Unknown'])    # a new release: add its name to brawlers.json
    ids = sorted(known, key=lambda i: known[i][0].lower())
    return ids, [known[i][0] for i in ids], [known[i][1] for i in ids]


def tables(days, ix):
    N = len(ix)
    maps, info, B, V, W, games = {}, {}, np.zeros((6, N, 2)), np.zeros((6, N, N, 2)), np.zeros((6, N, N, 2)), 0
    for d in days:
        games += d['games']
        for m, x in d['maps'].items():
            a = maps.setdefault(int(m), np.zeros((N, 2)))
            info[int(m)] = (x['name'], MODES.index(x['mode']))
            for b, nw in x['brawlers'].items():
                a[ix[int(b)]] += nw
        for mode, x in d['modes'].items():
            q = MODES.index(mode)
            for b, nw in x['brawlers'].items():
                B[q, ix[int(b)]] += nw
            for T, key, flip in ((V, 'vs', True), (W, 'with', False)):
                for p, (n, w) in x[key].items():
                    a, b = (ix[int(i)] for i in p.split('-'))
                    if a != b:
                        T[q, a, b] += n, w
                        T[q, b, a] += n, (n - w if flip else w)
    return dict(maps=maps, info=info, B=B, V=V, W=W, games=games)


def model(t, cls):
    """Log-odds tables. Every number leans on the broader one above it until it has enough games of its own."""
    names = sorted(set(cls))
    ci = np.array([names.index(c) for c in cls])
    shrink = lambda nw, prior, k: (nw[..., 1] + k * prior) / (nw[..., 0] + k)
    tot = t['B'].sum(0)
    p0 = tot[:, 1].sum() / tot[:, 0].sum()
    o = shrink(tot, p0, K['all'])
    m = shrink(t['B'], o[None], K['mode'])
    strength = {i: logit(shrink(a, m[t['info'][i][1]], K['map'])) - logit(p0) for i, a in t['maps'].items()}
    lo, lm = logit(o) - logit(p0), logit(m) - logit(p0)

    def edges(X, sign, k):
        def left(X, L):
            base = sig(L[:, None] + sign * L[None, :])
            return X[..., 1] - X[..., 0] * base, X[..., 0] * base * (1 - base)
        r, h = left(X.sum(0), lo)
        C = np.zeros((len(names),) * 2)
        for a in range(len(names)):
            for b in range(len(names)):
                q = np.ix_(ci == a, ci == b)
                C[a, b] = r[q].sum() / (h[q].sum() + 100)
        E = (r + k / 4 * C[ci][:, ci]) / (h + k / 4)
        out = np.zeros(X.shape[:3])
        for q in range(6):
            r, h = left(X[q], lm[q])
            out[q] = (r + K['vs_mode'] / 4 * E) / (h + K['vs_mode'] / 4)
        return out
    return dict(map=strength, vs=edges(t['V'], -1, K['vs']), syn=edges(t['W'], 1, K['pair']))


def features(mo, info, files, ix):
    X, y = [], []
    for f in files:
        rows = np.array([r[1:10] for r in load(f)['games'] if r[1] in mo['map'] and all(b in ix for b in r[3:9])])
        if not len(rows):
            continue
        G = np.vectorize(ix.get)(rows[:, 2:8])
        A, B = G[:, :3], G[:, 3:]
        ms = sorted(mo['map'])
        k = np.searchsorted(ms, rows[:, 0])
        S, q = np.stack([mo['map'][i] for i in ms]), np.array([info[i][1] for i in ms])[k]
        f1 = sum(S[k, A[:, i]] - S[k, B[:, i]] for i in range(3))
        f2 = sum(mo['vs'][q, A[:, i], B[:, j]] for i in range(3) for j in range(3))
        f3 = sum(mo['syn'][q, A[:, i], A[:, j]] - mo['syn'][q, B[:, i], B[:, j]] for i, j in ((0, 1), (0, 2), (1, 2)))
        X.append(np.stack([f1, f2, f3, np.where(rows[:, 8] < 3, 1, -1)], 1))
        y.append(rows[:, 1] == 0)
    return np.vstack(X), np.concatenate(y).astype(float)


def fit(X, y):
    w = np.zeros(X.shape[1])
    for _ in range(25):                                                 # Newton steps for logistic regression
        p = sig(X @ w)
        w += np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X + 1e-2 * np.eye(len(w)), X.T @ (y - p) - 1e-2 * w)
    return w


def main():
    files = sorted(glob.glob(f'{OUT}/days/*.json'))
    days = [load(f) for f in files]
    total = sum(d['games'] for d in days)
    print(f'{len(days)} days, {total:,} games')
    if total < 2000:
        return print('Too few games to build from yet.')
    ids, names, cls = roster(days)
    ix = {b: i for i, b in enumerate(ids)}
    game = lambda fs: [f.replace('/days/', '/games/') for f in fs]
    w, test = WEIGHTS, None
    full = [i for i, d in enumerate(days) if d['games'] >= 10000]
    if len(full) >= 4:                                                  # learn on older days, check on the newest
        a, b, c = full[:-2], full[-2], full[-1]
        t = tables([days[i] for i in a], ix)
        mo = model(t, cls)
        w = [max(0., float(x)) for x in fit(*features(mo, t['info'], game([files[b]]), ix))[:3]]
        X, y = features(mo, t['info'], game([files[c]]), ix)
        p = sig(X[:, :3] @ np.array(w))
        q, hit = np.maximum(p, 1 - p), (p > .5) == y
        cal = []
        for lo, hi in ((.5, .55), (.55, .6), (.6, .65), (.65, .7), (.7, 1)):
            s = (q >= lo) & (q < hi)
            cal.append([int(s.sum()), round(float(q[s].mean()), 3) if s.any() else None, round(float(hit[s].mean()), 3) if s.any() else None])
        test = dict(tested=len(y), acc=round(float(hit.mean()), 3), cal=cal)
        print('weights', np.round(w, 3), 'test', test)
    t = tables(days, ix)
    mo = model(t, cls)
    # maps in the current pool: those played on the newest full day
    recent = days[full[-1]] if full else days[-1]
    live = [int(m) for m, x in recent['maps'].items() if x['games'] >= .005 * recent['games']]
    order = sorted(live, key=lambda i: (t['info'][i][1], t['info'][i][0]))
    V, iu = t['V'].sum(0), np.triu_indices(len(ids), 1)
    b64 = lambda a, kind: base64.b64encode(a.astype(kind).tobytes()).decode()
    small = lambda a: np.clip(np.round(a * 200), -127, 127)
    data = dict(from_=days[0]['date'], to=days[-1]['date'], games=total, ready=total >= MIN_GAMES, **(test or {}), w=[round(x, 3) for x in w],
                names=names, cls=cls, maps=[dict(n=t['info'][i][0], m=t['info'][i][1], g=int(t['maps'][i][:, 0].sum() / 6)) for i in order],
                mapL=b64(np.clip(np.round(np.stack([mo['map'][i] for i in order]) * 1000), -32000, 32000), '<i2'),
                mapN=b64(np.stack([t['maps'][i][:, 0] for i in order]), '<u4'), mapW=b64(np.stack([t['maps'][i][:, 1] for i in order]), '<u4'),
                vs=b64(small(mo['vs']), 'i1'), syn=b64(small(mo['syn']), 'i1'), pn=b64(V[..., 0][iu], '<u4'), pw=b64(V[..., 1][iu], '<u4'), bits=32)
    with open(f'{OUT}/data.json', 'w') as f:
        json.dump(data, f, separators=(',', ':'))
    print(f'data.json: {len(order)} maps, {len(ids)} brawlers, ready={data["ready"]}')


if __name__ == '__main__':
    main()
