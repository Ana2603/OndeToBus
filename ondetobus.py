"""
OndeToBus — protótipo de rastreamento colaborativo de ônibus (Projeto Integrador I).
A recarga de cartão é SIMULADA.

Rodar:  pip install flask  &&  python ondetobus.py   ->  http://localhost:5000
Variáveis opcionais: PORT, FLASK_DEBUG ("1" liga debug), DB_PATH.
"""

import os
import sqlite3
import time
import json, math, hashlib
import urllib.request
import threading
import urllib.parse
from pathlib import Path
from flask import Flask, jsonify, request, g, render_template, send_from_directory
import functools
print = functools.partial(print, flush=True)  # o Render só mostra o log se a saída for descarregada na hora

BASE_DIR = Path(__file__).parent
DB_PATH = Path(os.environ.get("DB_PATH", BASE_DIR / "onibus.db"))

app = Flask(__name__)

# Linha 02 · Noêmia / Santa Helena / UFSM — com as DUAS viagens (rotas).
# "stops" = pontos nomeados (como na primeira versão do mapa).
# "routes" = traçados de cada viagem; os pontos são aproximados e o servidor
# os encaixa nas ruas reais via OSRM (dados do OpenStreetMap).
def _enderecos(txt):
    out = []
    for ln in txt.strip().splitlines():
        ln = ln.strip()
        if ln:
            out.append(ln)
    return out


# Paradas (endereços) de cada sentido, na ordem do percurso, conforme o app da TNSG.
# O servidor geocodifica cada endereço (Nominatim/OSM) e traça a rota pelas ruas (OSRM).
UFSM_HCB = _enderecos("""
UFSM - Casa do Estudante
Rodovia Taufik Germano, 2825
Estrada da Ferreira, 1805
Rua Olímpia de Paula, 858
Rua Rodolfo Ricardo Germano Drews, 567
Rua Gustavo Peixoto, 2373
Rua Inácio Xavier, 1229
Rua Olímpia de Paula, 245
Rua São João, 1436
Rua Alarico Ribeiro, 2519
Rua Marcelo Gama, 4403
Rua Marcelo Gama, 55
Rua Marechal Hermes, 173
Rua Bento Gonçalves, 325
Avenida Júlio de Castilhos, 963
Rua Senador Pinheiro Machado, 79
Avenida Júlio de Castilhos, 459
Travessa Francisco Gama, 22
Rua Saldanha Marinho, 1139
Rua Saldanha Marinho, 946
Rua Saldanha Marinho, 757
Rua Saldanha Marinho, 536
Rua Saldanha Marinho, 283
Rua Tiradentes, 872
""")

HCB_UFSM = _enderecos("""
Rua Tiradentes, 872
Rua Moron, 656
Rua Conde de Porto Alegre, 1271
Rua Doutor Liberato S Viêira da Cunha, 530
Rua Lib. Salzano V. da Cunha, 660
Rua Quinze de Novembro, 682
Rua Quinze de Novembro, 928
Rua Comendador Fontoura, 1016
Rua Marechal Floriano, 124
Rua David Barcelos, 190
Rua David Barcelos, 408
Rua David Barcelos, 704
Avenida Brasil, 446
Avenida Brasil, 745
Avenida Brasil, 988
Avenida Brasil, 1368
Avenida Brasil, 1450
Avenida Brasil, 1671
Rua Alarico Ribeiro, 1378
Rua Alarico Ribeiro, 2080
Rua Mário Godoy Ilha, 188
Rua Mário Godoy Ilha, 404
Rua Marcelo Gama, 5430
Rodovia Taufik Germano, 1374
Rodovia Taufik Germano, 2083
Rodovia Taufik Germano, 2863
UFSM
UFSM - Casa do Estudante
""")

LINES = [
    {
        "id": "02",
        "name": "02 · Noêmia / Santa Helena / UFSM",
        "color": "#1B7F4B",
        "stops": [
            {"name": "UFSM · Campus Cachoeira do Sul", "lat": -30.01397, "lng": -52.93531},
            {"name": "Hospital de Caridade (H)", "lat": -30.04550, "lng": -52.89500},
        ],
        "routes": [
            {"code": "002A", "name": "002A · UFSM → Rodoviária → HCB", "color": "#1E6FE0", "addresses": UFSM_HCB},
            {"code": "002B", "name": "002B · HCB → Rodoviária → UFSM", "color": "#E8590C", "addresses": HCB_UFSM},
        ],
    },
]

# --- Geocodificação + traçado pelas ruas ---------------------------------
# Tudo roda em segundo plano (thread) e é guardado em route_cache.json, então
# o site abre na hora e as rotas aparecem quando ficarem prontas (~1-2 min na
# primeira vez; depois vem do cache).
CACHE_FILE = DB_PATH.parent / "route_cache.json"
UA = {"User-Agent": "OndeToBus/1.0 (projeto academico UFSM Cachoeira do Sul)"}
VIEWBOX = "-52.97,-29.99,-52.86,-30.07"  # Cachoeira do Sul
_GEO = {}      # endereço -> [lat, lng] ou None
_ROUTES = {}   # chave -> {"path": [...], "stops": [...], "ready": True}
_started = False
CACHE_V = 3  # versão do cache de geocodificação (endereço -> coordenada)
ROUTE_V = 5  # mude para forçar recalcular as rotas (mantém as coordenadas já geocodificadas)
USE_DRAWN = os.environ.get("ONDETOBUS_USE_DRAWN", "0") == "1"  # rotas_desenhadas.json (desenho manual) só se pedir


def _load_cache():
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if data.get("v") != CACHE_V:
            return
        _GEO.update(data.get("geo", {}))
        if data.get("rv") == ROUTE_V:
            _ROUTES.update(data.get("routes", {}))
    except Exception:
        pass


def _save_cache():
    try:
        CACHE_FILE.write_text(json.dumps({"v": CACHE_V, "rv": ROUTE_V, "geo": _GEO, "routes": _ROUTES}), encoding="utf-8")
    except Exception:
        pass


def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.load(resp)


def _nominatim(params):
    q = urllib.parse.urlencode({**params, "format": "json", "limit": 1,
                                "viewbox": VIEWBOX, "bounded": 1})
    data = _get("https://nominatim.openstreetmap.org/search?" + q)
    time.sleep(1.1)  # política de uso: 1 requisição por segundo
    if data:
        return [float(data[0]["lat"]), float(data[0]["lon"])]
    return None


def _photon(q):
    url = "https://photon.komoot.io/api/?" + urllib.parse.urlencode(
        {"q": q, "lat": -30.03, "lon": -52.9, "limit": 3})
    data = _get(url)
    time.sleep(0.4)
    for f in data.get("features", []):
        lon, lat = f["geometry"]["coordinates"]
        if -30.07 < lat < -29.99 and -52.97 < lon < -52.86:
            return [lat, lon]
    return None


def _try(fn, *args):
    for _ in range(2):
        try:
            return fn(*args)
        except Exception:
            time.sleep(3)
    return None


UFSM_FALLBACK = [-30.01397, -52.93531]


def geocode(addr):
    if _GEO.get(addr):
        return _GEO[addr]
    if addr.startswith("UFSM"):
        res = _try(_nominatim, {"q": "Universidade Federal de Santa Maria, Cachoeira do Sul"})
        _GEO[addr] = res or UFSM_FALLBACK
        return _GEO[addr]
    rua, _, num = addr.partition(",")
    rua = rua.replace("Lib.", "Libero").strip()
    num = num.strip()
    base = {"city": "Cachoeira do Sul", "state": "Rio Grande do Sul", "country": "Brasil"}
    res = None
    if num:
        res = _try(_nominatim, {**base, "street": f"{num} {rua}"})
    if not res:
        res = _try(_photon, f"{rua} {num}, Cachoeira do Sul")
    if not res:
        res = _try(_nominatim, {**base, "street": rua})
    _GEO[addr] = res
    if not res:
        print(f"[geocode] NÃO achou: {addr}")
    return res


def _dist_km(a, b):
    import math
    dy = (a[0] - b[0]) * 111.0
    dx = (a[1] - b[1]) * 111.0 * math.cos(math.radians(a[0]))
    return math.hypot(dx, dy)


def _limpar(stops):
    """Remove paradas geocodificadas no lugar errado (picos que vão longe e voltam)."""
    while len(stops) > 2:
        worst, wv = None, 1.2
        for i in range(1, len(stops) - 1):
            a, b, c = stops[i - 1]["pt"], stops[i]["pt"], stops[i + 1]["pt"]
            det = _dist_km(a, b) + _dist_km(b, c) - _dist_km(a, c)
            if det > wv:
                worst, wv = i, det
        if worst is None:
            break
        del stops[worst]
    while len(stops) > 2 and _dist_km(stops[-1]["pt"], stops[-2]["pt"]) > 2.5:
        del stops[-1]
    while len(stops) > 2 and _dist_km(stops[0]["pt"], stops[1]["pt"]) > 2.5:
        del stops[0]
    return stops


def _build_route(key, route):
    stops = []
    for addr in route["addresses"]:
        pt = geocode(addr)
        if not pt:
            continue
        if stops and _dist_km(stops[-1]["pt"], pt) < 0.04:   # mesmo ponto / quase colado
            continue
        stops.append({"label": addr, "pt": pt})
    _save_cache()
    stops = _limpar(stops)
    pts = [s["pt"] for s in stops]
    path, ok = [], False
    print(f"[rota {key}] {len(pts)} paradas geocodificadas de {len(route['addresses'])}")
    if len(pts) >= 2:
        coords = ";".join(f"{lng},{lat}" for lat, lng in pts)
        url = (OSRM_URL + "/route/v1/driving/" + coords +
               "?geometries=geojson&overview=full&continue_straight=true")
        for _ in range(3):
            try:
                data = _get(url)
                if data.get("code") == "Ok" and data.get("routes"):
                    path = [[la, ln] for ln, la in data["routes"][0]["geometry"]["coordinates"]]
                    path = _dedupe(_tirar_esporas(path))
                    ok = True
                    break
                print(f"[rota {key}] OSRM respondeu:", data.get("code"))
            except Exception as e:
                print(f"[rota {key}] OSRM falhou:", e)
            time.sleep(3)
    # sem o traçado das ruas, não mostra nada (nunca uma reta fora das ruas) e tenta de novo depois
    _ROUTES[key] = {
        "path": path if ok else [],
        "stops": [{"name": s["label"], "lat": s["pt"][0], "lng": s["pt"][1]} for s in stops],
        "ready": ok,
    }
    _save_cache()


def _worker():
    # Repete (a cada 30 s) até todas as rotas ficarem prontas: se o Nominatim/OSRM
    # falhar ou demorar na 1ª vez, não fica "carregando" para sempre.
    print("[rotas] iniciando montagem das rotas (geocodificação + OSRM)")
    while True:
        faltam = False
        for line in LINES:
            for i, r in enumerate(line["routes"]):
                key = f'{line["id"]}-{i}'
                if _ROUTES.get(key, {}).get("ready"):
                    continue
                dr = _drawn() if USE_DRAWN else {}
                if key in dr and not dr[key].get("snap"):
                    continue                     # já tem rota gravada: não perde tempo geocodificando
                try:
                    _build_route(key, r)
                except Exception as e:
                    print(f"[rota {key}] erro:", e)
                if not _ROUTES.get(key, {}).get("ready"):
                    faltam = True
        if not faltam:
            print("[rotas] todas as rotas prontas")
            return
        time.sleep(30)


def start_routes():
    global _started
    if _started:
        return
    _started = True
    _load_cache()
    threading.Thread(target=_worker, daemon=True).start()


# --- Trechos a remover (laços / ganchos) ----------------------------------
# Locais marcados no mapa onde o traçado entra numa rua lateral e volta
# (por causa de paradas geocodificadas em ruas laterais). Em cada local o
# servidor procura o desvio (um trecho que sai da rua principal e volta perto
# do mesmo ponto) e o apaga, ligando direto os dois lados.
# lat/lng = centro da marcação, r = raio em metros.
LIMPAR_TRECHOS = [
    {"nome": "gancho Rodovia/BR-153", "lat": -30.006059, "lng": -52.932795, "r": 161},
    {"nome": "laco Noemia", "lat": -30.007971, "lng": -52.93111, "r": 230},
    {"nome": "laco Drews (praca)", "lat": -30.015152, "lng": -52.920299, "r": 206},
    {"nome": "desvio Tibirica", "lat": -30.017198, "lng": -52.92491, "r": 257},
    {"nome": "laco Rio Branco", "lat": -30.021845, "lng": -52.913479, "r": 283},
    {"nome": "gancho Goncalves", "lat": -30.02109, "lng": -52.91778, "r": 189},
]
_LIMPO = {}  # cache: (chave, tamanho, 1º ponto, último ponto) -> (path, stops)


def _xy(p, lat0, lng0):
    import math
    return ((p[1] - lng0) * 111320.0 * math.cos(math.radians(lat0)), (p[0] - lat0) * 111320.0)


def _tirar_desvios(path, spots=None, max_iter=2):
    """Apaga, perto de cada local marcado, o desvio de maior 'sobra' (trecho
    muito mais longo que a distância em linha reta entre sua entrada e saída)."""
    import math
    spots = LIMPAR_TRECHOS if spots is None else spots
    p = [list(q) for q in path]
    if len(p) < 6:
        return p
    for sp in spots:
        for _ in range(max_iter):
            n = len(p)
            lat0, lng0 = sp["lat"], sp["lng"]
            xy = [_xy(q, lat0, lng0) for q in p]
            cum = [0.0]
            for i in range(1, n):
                cum.append(cum[-1] + math.dist(xy[i - 1], xy[i]))
            R = sp["r"]
            dist_c = [math.hypot(x, y) for x, y in xy]
            idx = [i for i in range(n) if dist_c[i] <= R + 40]
            best = None
            for a, i in enumerate(idx):
                for j in idx[a + 3:]:
                    d = math.dist(xy[i], xy[j])
                    L = cum[j] - cum[i]
                    if d > 200 or L > 700 or L < d + 90 or L < 1.8 * d:
                        continue
                    if sum(1 for k in range(i + 1, j) if dist_c[k] <= R) < 3:
                        continue
                    key = (round((L - d) / 15.0), -L)
                    if best is None or key > best[0]:
                        best = (key, i, j)
            if best is None:
                break
            _, i, j = best
            p = p[:i + 1] + p[j:]
    return p


def _nearest_on(path, pt):
    best, bd = None, 1e18
    for q in path:
        d = _dist_km(q, pt)
        if d < bd:
            best, bd = q, d
    return best, bd * 1000.0


def _limpar_rota(key, c):
    """Aplica _tirar_desvios ao traçado e reposiciona paradas que ficaram fora."""
    path = c.get("path", [])
    if len(path) < 6 or not c.get("ready"):
        return path, c.get("stops", [])
    ck = (key, len(path), tuple(path[0]), tuple(path[-1]))
    if ck in _LIMPO:
        return _LIMPO[ck]
    clean = _tirar_desvios(path)
    stops = []
    for s in c.get("stops", []):
        pt = [s["lat"], s["lng"]]
        near_spot = any(_dist_km(pt, [sp["lat"], sp["lng"]]) * 1000 <= sp["r"] + 60 for sp in LIMPAR_TRECHOS)
        if near_spot:
            q, d = _nearest_on(clean, pt)
            if q is not None and 30 < d < 300:       # parada ficou fora da rota: encosta nela
                s = {**s, "lat": q[0], "lng": q[1]}
        stops.append(s)
    _LIMPO.clear() if len(_LIMPO) > 20 else None
    _LIMPO[ck] = (clean, stops)
    return clean, stops



# --- Rotas gravadas (traçadas a partir das fotos do app) --------------------
# rotas_desenhadas.json (raiz do projeto): "02-0" = 002A (UFSM → HCB), "02-1" = 002B (HCB → UFSM).
# Carregam na hora, sem geocodificar endereço nem chamar o OSRM para desenhar.
# "snap": o servidor ainda alinha/encaixa nas ruas em segundo plano (e o mapa se atualiza sozinho).
# "frame": rotas com a mesma moldura recebem o mesmo deslocamento de alinhamento.
DRAWN_COMMITTED = BASE_DIR / "rotas_desenhadas.json"
_DRAWN = {"sig": None, "data": {}}


def _drawn():
    sig = []
    for f in (DRAWN_COMMITTED,):
        try:
            st = f.stat()
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    if sig != _DRAWN["sig"]:
        data = {}
        for f in (DRAWN_COMMITTED,):
            try:
                data.update(json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                pass
        _DRAWN["sig"], _DRAWN["data"] = sig, data
    return _DRAWN["data"]


# ---- encaixe automático de rotas desenhadas ("snap": true) nas ruas, em segundo plano ----
_SNAP = {}          # chave -> {"sig": str, "path": [...] | None}
_SNAP_FILE = DB_PATH.parent / "snap_cache.json"


def _hav(a, b):
    return 111320 * math.hypot(b[0] - a[0], (b[1] - a[1]) * math.cos(math.radians(a[0])))


def _densify(path, step=25):
    out = [path[0]]
    for a, b in zip(path, path[1:]):
        n = max(1, int(_hav(a, b) // step))
        for k in range(1, n + 1):
            out.append([a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n])
    return out


def _dist_to(path, pt):
    best = 1e12
    for a, b in zip(path, path[1:]):
        k = math.cos(math.radians(pt[0]))
        ax, ay, bx, by, px, py = a[1] * k, a[0], b[1] * k, b[0], pt[1] * k, pt[0]
        dx, dy = bx - ax, by - ay
        t = 0 if dx == dy == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, 111320 * math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def _length(p):
    return sum(_hav(a, b) for a, b in zip(p, p[1:]))


def _dtmap(olds, cell=15, margin=2000):
    """Mapa de distância (em células) até as rotas de referência, para comparar posições rapidamente."""
    ky = 111320.0
    kx = ky * math.cos(math.radians(olds[0][0][0]))
    pts = [(q[1] * kx, q[0] * ky) for o in olds for q in _densify(o, cell)]
    minx = min(x for x, _ in pts) - margin
    miny = min(y for _, y in pts) - margin
    W = int((max(x for x, _ in pts) + margin - minx) / cell) + 1
    H = int((max(y for _, y in pts) + margin - miny) / cell) + 1
    d = [1e9] * (W * H)
    for x, y in pts:
        d[int((y - miny) / cell) * W + int((x - minx) / cell)] = 0
    r2 = 1.414
    for j in range(H):
        row = j * W
        for i in range(W):
            v = d[row + i]
            if v:
                if i:
                    v = min(v, d[row + i - 1] + 1)
                if j:
                    up = row - W + i
                    v = min(v, d[up] + 1)
                    if i:
                        v = min(v, d[up - 1] + r2)
                    if i < W - 1:
                        v = min(v, d[up + 1] + r2)
                d[row + i] = v
    for j in range(H - 1, -1, -1):
        row = j * W
        for i in range(W - 1, -1, -1):
            v = d[row + i]
            if v:
                if i < W - 1:
                    v = min(v, d[row + i + 1] + 1)
                if j < H - 1:
                    dn = row + W + i
                    v = min(v, d[dn] + 1)
                    if i < W - 1:
                        v = min(v, d[dn + 1] + r2)
                    if i:
                        v = min(v, d[dn - 1] + r2)
                d[row + i] = v
    return d, (minx, miny, W, H, cell, kx, ky)


def _apply(path, tf):
    """Aplica a transformação {"c": [lat, lng], "f": escala, "dx": m leste, "dy": m norte}."""
    ky = 111320.0
    kx = ky * math.cos(math.radians(tf["c"][0]))
    return [[tf["c"][0] + ((q[0] - tf["c"][0]) * tf["f"] * ky + tf["dy"]) / ky,
             tf["c"][1] + ((q[1] - tf["c"][1]) * tf["f"] * kx + tf["dx"]) / kx] for q in path]


def _align(paths, olds):
    """Acha escala + deslocamento (sem girar) que encaixam o desenho nas ruas da rota automática
    (OSRM = em cima das ruas reais). Só confia nos trechos parecidos: usa os 55% de pontos mais
    próximos. Devolve (transformação, erro médio em metros)."""
    d, (minx, miny, W, H, cell, kx, ky) = _dtmap(olds)
    allp = [q for p in paths for q in p]
    c = [sum(q[0] for q in allp) / len(allp), sum(q[1] for q in allp) / len(allp)]
    mine = [((q[1] - c[1]) * kx, (q[0] - c[0]) * ky) for p in paths for q in _densify(p, 40)]
    cx, cy = c[1] * kx - minx, c[0] * ky - miny
    k = max(1, int(len(mine) * 0.55))

    def cost(f, dx, dy):
        ds = []
        for x, y in mine:
            i = int((cx + x * f + dx) / cell)
            j = int((cy + y * f + dy) / cell)
            ds.append(min(d[j * W + i] * cell, 100.0) if 0 <= i < W and 0 <= j < H else 100.0)
        ds.sort()
        return sum(ds[:k]) / k + 0.004 * math.hypot(dx, dy) + 15 * abs(math.log(f))

    best = (1e9, 1, 0, 0)

    def sweep(fs, rng, step, ctr):
        nonlocal best
        n = int(rng // step)
        for f in fs:
            for i in range(-n, n + 1):
                for j in range(-n, n + 1):
                    dx, dy = ctr[0] + i * step, ctr[1] + j * step
                    v = cost(f, dx, dy)
                    if v < best[0]:
                        best = (v, f, dx, dy)

    sweep([0.72 + 0.04 * i for i in range(20)], 1200, 30, (0, 0))
    for fr, rng, step in ((0.03, 60, 10), (0.008, 14, 3)):
        _, f0, dx0, dy0 = best
        sweep([f0 + fr * t / 4 for t in range(-4, 5)], rng, step, (dx0, dy0))
    v, f, dx, dy = best
    tf = {"c": c, "f": round(f, 5), "dx": round(dx, 1), "dy": round(dy, 1)}
    print(f"alinhamento: escala x{f:.3f}, {dx:.0f} m leste, {dy:.0f} m norte; erro médio {v:.1f} m")
    return tf, v


_SHIFT = {}                 # chave da "moldura" -> {"sig", "d": (dlat, dlng) | None}
_LOCK = threading.Lock()


def _md5(obj):
    return hashlib.md5(json.dumps(obj).encode()).hexdigest()


def _cache_read():
    try:
        return json.loads(_SNAP_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _cache_put(k, v):
    try:
        c = _cache_read()
        c[k] = v
        _SNAP_FILE.write_text(json.dumps(c), encoding="utf-8")
    except Exception:
        pass


def _group(fkey):
    return [k for k, v in _drawn().items() if k == fkey or v.get("frame") == fkey]


def _shift_for(fkey):
    """Transformação (escala + deslocamento) que encaixa os desenhos nas ruas reais.
    Calculada uma vez, comparando com as rotas automáticas (OSRM, em cima das ruas) da moldura."""
    drawn = _drawn()
    keys = _group(fkey)
    mine = [drawn[k]["path"] for k in keys]
    sig = _md5(mine)
    with _LOCK:
        c = _SHIFT.get(fkey) or _cache_read().get("shift3:" + fkey)
        if c and c.get("sig") == sig:
            _SHIFT[fkey] = c
            return c.get("tf"), c.get("info", "")
        for _ in range(90):                       # espera as rotas automáticas (até ~3 min)
            if all(_ROUTES.get(k, {}).get("ready") for k in keys):
                break
            time.sleep(2)
        olds = [_ROUTES[k]["path"] for k in keys if len(_ROUTES.get(k, {}).get("path") or []) > 5]
        tf, info = None, "sem referência"
        if olds:
            tf, err = _align(mine, olds)
            info = f"alinhado (erro {err:.0f} m, escala x{tf['f']:.2f})"
            if err > 30:
                print("alinhamento ruim, mantendo posição original")
                tf, info = None, f"alinhamento ruim ({err:.0f} m)"
        c = {"sig": sig, "tf": tf, "info": info}
        _SHIFT[fkey] = c
        _cache_put("shift3:" + fkey, c)
        return tf, info


def _publish(key, sig, path, info=""):
    rev = (_SNAP.get(key) or {}).get("rev", 0) + 1
    _SNAP[key] = {"sig": sig, "path": path, "rev": rev, "busy": True, "info": info, "ok": False, "retry": 1e18}
    return rev


# --- Encaixe nas ruas por ROTEAMENTO (OSRM /route) ---------------------------
# O desenho só tem os "cantos" do trajeto, com retas longas entre eles. Em vez de
# colar pontos da reta nas ruas (o que falha e deixava a reta crua no mapa), o
# servidor pede ao OSRM a rota pelas ruas passando pelos cantos (+ pontos
# intermediários nas retas longas, para não fugir do traçado), confere se o
# resultado ficou perto do desenho e só então o usa.
OSRM_URL = os.environ.get("OSRM_URL", "https://router.project-osrm.org").rstrip("/")
SNAP_V = 4            # mude para forçar recalcular o encaixe (invalida snap_cache.json)
ALIGN = os.environ.get("ONDETOBUS_ALIGN", "0") == "1"   # alinhamento global antigo (opcional)
GAP = 300             # m: distância máxima entre pontos de passagem numa reta longa
WIN = 14              # pontos de passagem por requisição ao OSRM


def _sig(d):
    return _md5([SNAP_V, d["path"]])


def _route_osrm(pts, radii, straight):
    coords = ";".join(f"{p[1]:.6f},{p[0]:.6f}" for p in pts)
    url = (f"{OSRM_URL}/route/v1/driving/{coords}?geometries=geojson&overview=full&steps=false"
           f"&alternatives=false&continue_straight={'true' if straight else 'false'}"
           f"&radiuses=" + ";".join(str(int(r)) for r in radii))
    for _ in range(2):
        try:
            j = _get(url)
            time.sleep(0.25)
            if j.get("code") == "Ok" and j.get("routes"):
                return [[la, ln] for ln, la in j["routes"][0]["geometry"]["coordinates"]]
            return None                       # NoSegment/NoRoute: tentar outra estratégia
        except Exception as e:
            print("osrm:", e)
            time.sleep(2)
    return None


def _waypoints(sub):
    """Cantos do desenho (is_corner=True) + pontos intermediários nas retas longas."""
    out = [(sub[0], True)]
    for a, b in zip(sub, sub[1:]):
        n = int(_hav(a, b) // GAP)
        for k in range(1, n + 1):
            t = k / (n + 1)
            out.append(([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t], False))
        out.append((b, True))
    return out


def _windows(path):
    """Fatias do desenho (compartilham o canto da ponta) com até WIN pontos de passagem."""
    wins, s = [], 0
    while s < len(path) - 1:
        e = s + 1
        while e < len(path) - 1 and len(_waypoints(path[s:e + 2])) <= WIN:
            e += 1
        wins.append(path[s:e + 1])
        s = e
    return wins


def _cost(route, ref):
    """(custo, aceitável). Mede o quanto a rota pelas ruas se afasta do desenho e vice-versa."""
    d1 = sorted(_dist_to(ref, q) for q in _densify(route, 20))
    p90 = d1[max(0, int(0.9 * len(d1)) - 1)]
    d2 = max(_dist_to(route, q) for q in _densify(ref, 25))
    ratio = _length(route) / max(_length(ref), 1)
    cost = p90 + 0.5 * d2 + 40 * abs(math.log(max(ratio, 0.1)))
    ok = p90 <= 110 and d2 <= 220 and 0.75 <= ratio <= 1.8
    return cost, ok


def _snap_window(ref):
    """Melhor rota pelas ruas para uma fatia do desenho, ou None."""
    wps = _waypoints(ref)
    pts = [p for p, _ in wps]
    best = None
    for mult in (1.0, 2.0):
        for straight in (True, False):
            radii = [(80 if c else 50) * mult for _, c in wps]
            r = _route_osrm(pts, radii, straight)
            if not r or len(r) < 2:
                continue
            r = _tirar_esporas(r)
            cost, ok = _cost(r, ref)
            if ok:
                return r, True
            if best is None or cost < best[0]:
                best = (cost, r)
    if best and best[0] <= 300:               # imperfeita, mas ainda bem perto do desenho
        return best[1], False
    return None, False


def _tirar_esporas(p, tol=6.0, maxloop=260.0):
    """Remove 'esporas': a rota entra num ponto (ex.: parada em rua lateral) e volta pelo
    mesmo caminho. Só apaga idas-e-voltas finas e curtas; contornos de quarteirão ficam."""
    p = [list(q) for q in p]
    i = 0
    while i < len(p) - 2:
        removed = False
        acc = 0.0
        for j in range(i + 1, min(len(p), i + 60)):
            acc += _hav(p[j - 1], p[j])
            if acc > maxloop:
                break
            if j > i + 1 and _hav(p[i], p[j]) <= tol:
                loop = p[i:j + 1]
                far = max(range(len(loop)), key=lambda k: _hav(loop[0], loop[k]))
                out, back = loop[:far + 1], loop[far:]
                if all(_dist_to(out, q) <= tol for q in back):
                    p = p[:i + 1] + p[j + 1:]
                    removed = True
                    break
        if not removed:
            i += 1
    return p


def _dedupe(p):
    out = [p[0]]
    for q in p[1:]:
        if _hav(out[-1], q) > 0.5:
            out.append(q)
    return out


def _snap_by_routing(path):
    """-> (caminho final, trechos colados, total de trechos)."""
    final, good, total = [], 0, 0
    for ref in _windows(path):
        total += 1
        r, ok = _snap_window(ref)
        if r:
            good += 1
            if not ok:
                print("trecho com encaixe aproximado perto de", [round(x, 5) for x in ref[0]])
        else:
            print("trecho NÃO encaixado (mantido como desenho) perto de", [round(x, 5) for x in ref[0]])
        seg = r or _densify(ref)
        final.extend(seg)
    return _dedupe(final), good, total


def _snap_job(key, d, sig):
    path, info = d["path"], "encaixando nas ruas…"
    good = total = 0
    try:
        if ALIGN:
            tf, info = _shift_for(d.get("frame") or key)
            if tf:
                path = _apply(path, tf)
        _publish(key, sig, path, info)            # já mostra o desenho (tracejado) enquanto calcula
        final, good, total = _snap_by_routing(path)
        info = f"{good}/{total} trechos colados nas ruas" if good else "não foi possível acessar o OSRM"
        path = final or path
    except Exception as e:
        print("encaixe falhou:", key, e)
        info = "não colou nas ruas"
    rev = (_SNAP.get(key) or {}).get("rev", 0) + 1
    ok = bool(total) and good == total
    # sem nenhum trecho colado (ex.: sem internet): não grava no cache e tenta de novo em 2 min
    retry = 1e18 if good else time.time() + 120
    _SNAP[key] = {"sig": sig, "path": path, "rev": rev, "busy": False, "info": info, "ok": ok, "retry": retry}
    if good:
        _cache_put(key, {"sig": sig, "path": path, "rev": rev, "info": info, "ok": ok})


def _snapped(key, d):
    """(caminho, revisão, info, colado). Mostra o desenho na hora; o encaixe chega depois, em segundo plano."""
    sig = _sig(d)
    st = _SNAP.get(key)
    if st is None:
        c = _cache_read().get(key)
        if c and c.get("sig") == sig:
            st = _SNAP[key] = {**c, "busy": False, "retry": 1e18}
    if st and st.get("sig") == sig and (st.get("busy") or time.time() < st.get("retry", 1e18)):
        return st["path"], st.get("rev", 0), st.get("info", ""), bool(st.get("ok"))
    rev0 = (st or {}).get("rev", 0)
    _SNAP[key] = {"sig": sig, "path": d["path"], "rev": rev0, "busy": True, "info": "encaixando nas ruas…", "ok": False, "retry": 1e18}
    threading.Thread(target=_snap_job, args=(key, d, sig), daemon=True).start()
    return d["path"], rev0, "encaixando nas ruas…", False


def line_routes(line):
    start_routes()
    out = []
    for i, r in enumerate(line.get("routes", [])):
        key = f'{line["id"]}-{i}'
        c = _ROUTES.get(key, {})
        d = _drawn().get(key) if USE_DRAWN else None
        rev, info, snapped = 0, "", True
        if d and len(d.get("path", [])) >= 2:                 # rota gravada em rotas_desenhadas.json
            c = {"ready": True}
            stops = d.get("stops", [])
            snapped = True
            if d.get("snap"):
                path, rev, info, snapped = _snapped(key, d)
                if len(stops) >= 2:                           # as paradas acompanham as pontas da rota
                    stops = [dict(stops[0], lat=path[0][0], lng=path[0][1]),
                             dict(stops[-1], lat=path[-1][0], lng=path[-1][1])]
            else:
                path = d["path"]
        else:
            path, stops = _limpar_rota(key, c)
        out.append({
            "name": r["name"],
            "code": r.get("code", ""),
            "color": r.get("color", line["color"]),
            "path": path,
            "stops": stops,
            "ready": bool(c.get("ready")),
            "rev": rev,
            "info": info,
            "snapped": snapped,
        })
    return out


STATUS_LABELS = {"no_horario": "No horário", "atrasado": "Atrasado", "quebrado": "Quebrado"}


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    fresh = not DB_PATH.exists()
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, line_id TEXT NOT NULL,
            lat REAL NOT NULL, lng REAL NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL)"""
    )
    conn.execute("CREATE TABLE IF NOT EXISTS cards (number TEXT PRIMARY KEY, balance REAL NOT NULL)")
    conn.commit()
    if fresh:
        now = time.time()
        for line in LINES:
            first = line["stops"][0]
            conn.execute(
                "INSERT INTO reports (line_id, lat, lng, status, created_at) VALUES (?,?,?,?,?)",
                (line["id"], first["lat"], first["lng"], "no_horario", now - 60),
            )
        conn.execute("INSERT OR IGNORE INTO cards (number, balance) VALUES (?, ?)", ("**** 4821", 12.40))
        conn.commit()
    conn.close()


@app.route("/")
def index():
    return render_template("index.html", lines=LINES)


@app.route("/sw.js")
def service_worker():
    response = send_from_directory(app.static_folder, "sw.js")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Content-Type"] = "application/javascript"
    return response


@app.route("/api/lines")
def api_lines():
    return jsonify([{**l, "routes": line_routes(l)} for l in LINES])


@app.route("/api/status")
def api_status():
    db = get_db()
    result = []
    for line in LINES:
        row = db.execute(
            "SELECT * FROM reports WHERE line_id = ? ORDER BY created_at DESC LIMIT 1", (line["id"],)
        ).fetchone()
        reporters = db.execute(
            "SELECT COUNT(*) AS c FROM reports WHERE line_id = ? AND created_at > ?",
            (line["id"], time.time() - 900),
        ).fetchone()["c"]
        result.append({
            "id": line["id"],
            "name": line["name"],
            "color": line["color"],
            "stops": line.get("stops", []),
            "routes": line_routes(line),
            "status": row["status"] if row else None,
            "status_label": STATUS_LABELS.get(row["status"]) if row else "Sem relatos",
            "lat": row["lat"] if row else None,
            "lng": row["lng"] if row else None,
            "seconds_ago": int(time.time() - row["created_at"]) if row else None,
            "reporters": reporters,
        })
    return jsonify(result)


@app.route("/api/report", methods=["POST"])
def api_report():
    data = request.get_json(force=True) or {}
    line_id, lat, lng = data.get("line_id"), data.get("lat"), data.get("lng")
    status = data.get("status", "no_horario")
    if line_id not in {l["id"] for l in LINES}:
        return jsonify({"error": "Linha inválida"}), 400
    if status not in STATUS_LABELS:
        return jsonify({"error": "Status inválido"}), 400
    if lat is None or lng is None:
        return jsonify({"error": "Localização ausente"}), 400
    db = get_db()
    db.execute(
        "INSERT INTO reports (line_id, lat, lng, status, created_at) VALUES (?,?,?,?,?)",
        (line_id, lat, lng, status, time.time()),
    )
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/recharge", methods=["POST"])
def api_recharge():
    """Recarga SIMULADA — nenhum pagamento real é processado."""
    data = request.get_json(force=True) or {}
    card_number = data.get("card_number", "**** 4821")
    try:
        amount = float(data.get("amount", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Valor inválido"}), 400
    if amount <= 0 or amount > 200:
        return jsonify({"error": "Informe um valor entre R$ 1 e R$ 200"}), 400
    db = get_db()
    row = db.execute("SELECT * FROM cards WHERE number = ?", (card_number,)).fetchone()
    if row is None:
        db.execute("INSERT INTO cards (number, balance) VALUES (?, ?)", (card_number, 0))
        balance = 0
    else:
        balance = row["balance"]
    new_balance = round(balance + amount, 2)
    db.execute("UPDATE cards SET balance = ? WHERE number = ?", (new_balance, card_number))
    db.commit()
    return jsonify({"ok": True, "simulated": True, "card_number": card_number,
                    "amount": amount, "new_balance": new_balance})


@app.route("/api/card")
def api_card():
    card_number = request.args.get("number", "**** 4821")
    row = get_db().execute("SELECT * FROM cards WHERE number = ?", (card_number,)).fetchone()
    return jsonify({"card_number": card_number, "balance": row["balance"] if row else 0})


init_db()  # roda também sob gunicorn (Render), não só com "python ondetobus.py"


if __name__ == "__main__":
    porta = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=porta, debug=os.environ.get("FLASK_DEBUG", "0") == "1")
