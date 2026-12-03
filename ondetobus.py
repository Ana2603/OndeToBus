"""
OndeToBus — protótipo de rastreamento colaborativo de ônibus (Projeto Integrador I).
A recarga de cartão é SIMULADA.

Rodar:  pip install flask  &&  python ondetobus.py   ->  http://localhost:5000
Variáveis opcionais: PORT, FLASK_DEBUG ("1" liga debug), DB_PATH.

Traçado das rotas
-----------------
As linhas do mapa vêm de rotas_oficiais.json (002A e 002B). O traçado foi gerado
UMA VEZ pelo OSRM (ruas do OpenStreetMap) passando por pontos escolhidos à mão
em cima das ruas certas, e conferido rua por rua com o itinerário da TNSG.
Por isso o site não geocodifica endereço nenhum: o traçado não "pula" para
ruas que não são da rota. Para mudar um trecho, edite os pontos em
ferramentas/gerar_rotas.py e rode o script de novo (ele reescreve o JSON).
"""

import json
import math
import os
import sqlite3
import time
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request, send_from_directory

BASE_DIR = Path(__file__).parent
DB_PATH = Path(os.environ.get("DB_PATH", BASE_DIR / "onibus.db"))
ROTAS_FILE = BASE_DIR / "rotas_oficiais.json"

app = Flask(__name__)

# Linha 02 · Noêmia / Santa Helena / UFSM — com as DUAS viagens (rotas A e B).
LINES = [
    {
        "id": "02",
        "name": "02 · Noêmia / Santa Helena / UFSM",
        "color": "#1B7F4B",
        "stops": [
            {"name": "UFSM · Campus Cachoeira do Sul", "lat": -30.01103, "lng": -52.94114},
            {"name": "Hospital de Caridade e Beneficência (HCB)", "lat": -30.05183, "lng": -52.89040},
        ],
        "routes": [
            {"code": "002A", "name": "002A · UFSM → Rodoviária → HCB", "short": "UFSM → HCB", "color": "#1E6FE0"},
            {"code": "002B", "name": "002B · HCB → Rodoviária → UFSM", "short": "HCB → UFSM", "color": "#E8590C"},
        ],
    },
]

# --- Traçados fixos ----------------------------------------------------------
_ROTAS = {"sig": None, "data": {}}


def _rotas():
    """Lê rotas_oficiais.json (relê sozinho se o arquivo mudar)."""
    try:
        st = ROTAS_FILE.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if sig != _ROTAS["sig"]:
        try:
            _ROTAS["data"] = json.loads(ROTAS_FILE.read_text(encoding="utf-8"))
        except Exception as e:  # arquivo corrompido: mantém o que já tinha
            print("rotas_oficiais.json inválido:", e)
        _ROTAS["sig"] = sig
    return _ROTAS["data"]


def line_routes(line):
    data = _rotas()
    out = []
    for r in line.get("routes", []):
        d = data.get(r["code"], {})
        path = d.get("path", [])
        out.append({
            "code": r["code"],
            "name": r["name"],
            "short": r.get("short", ""),
            "color": r.get("color", line["color"]),
            "path": path,
            "stops": d.get("stops", []),
            "ready": len(path) >= 2,
            "snapped": True,
            "rev": 0,
            "info": "",
        })
    return out


def _route_codes(line):
    return {r["code"] for r in line.get("routes", [])}


def _dist_to_path(path, lat, lng):
    """Distância (m) do ponto até o traçado e o ponto mais próximo sobre ele."""
    best = (1e18, None)
    k = math.cos(math.radians(lat))
    px, py = lng * k * 111320.0, lat * 111320.0
    for a, b in zip(path, path[1:]):
        ax, ay = a[1] * k * 111320.0, a[0] * 111320.0
        bx, by = b[1] * k * 111320.0, b[0] * 111320.0
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy or 1.0
        t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / l2))
        qx, qy = ax + vx * t, ay + vy * t
        d = math.hypot(px - qx, py - qy)
        if d < best[0]:
            best = (d, [qy / 111320.0, qx / (k * 111320.0)])
    return best


STATUS_LABELS = {"no_horario": "No horário", "atrasado": "Atrasado", "quebrado": "Quebrado"}
SNAP_MAX_M = 250  # relato até 250 m da rota: o marcador "encosta" na linha da rota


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
            lat REAL NOT NULL, lng REAL NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL,
            route_code TEXT)"""
    )
    # bancos criados pela versão anterior não têm a coluna route_code
    cols = {row[1] for row in conn.execute("PRAGMA table_info(reports)")}
    if "route_code" not in cols:
        conn.execute("ALTER TABLE reports ADD COLUMN route_code TEXT")
    conn.execute("CREATE TABLE IF NOT EXISTS cards (number TEXT PRIMARY KEY, balance REAL NOT NULL)")
    conn.commit()
    if fresh:
        now = time.time()
        for line in LINES:
            first = line["stops"][0]
            code = line["routes"][0]["code"] if line.get("routes") else None
            conn.execute(
                "INSERT INTO reports (line_id, route_code, lat, lng, status, created_at) VALUES (?,?,?,?,?,?)",
                (line["id"], code, first["lat"], first["lng"], "no_horario", now - 60),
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


def _report_json(row, path=None):
    if not row:
        return {"status": None, "status_label": "Sem relatos", "lat": None, "lng": None,
                "seconds_ago": None, "off_route_m": None}
    lat, lng, off = row["lat"], row["lng"], None
    if path and len(path) >= 2:
        d, q = _dist_to_path(path, lat, lng)
        off = round(d)
        if q is not None and d <= SNAP_MAX_M:
            lat, lng = round(q[0], 6), round(q[1], 6)
    return {
        "status": row["status"],
        "status_label": STATUS_LABELS.get(row["status"], row["status"]),
        "lat": lat,
        "lng": lng,
        "seconds_ago": int(time.time() - row["created_at"]),
        "off_route_m": off,
    }


@app.route("/api/status")
def api_status():
    db = get_db()
    since = time.time() - 900
    result = []
    for line in LINES:
        routes = line_routes(line)
        row = db.execute(
            "SELECT * FROM reports WHERE line_id = ? ORDER BY created_at DESC LIMIT 1", (line["id"],)
        ).fetchone()
        reporters = db.execute(
            "SELECT COUNT(*) AS c FROM reports WHERE line_id = ? AND created_at > ?", (line["id"], since)
        ).fetchone()["c"]
        for r in routes:
            rrow = db.execute(
                "SELECT * FROM reports WHERE line_id = ? AND route_code = ? ORDER BY created_at DESC LIMIT 1",
                (line["id"], r["code"]),
            ).fetchone()
            r["report"] = _report_json(rrow, r["path"])
            r["reporters"] = db.execute(
                "SELECT COUNT(*) AS c FROM reports WHERE line_id = ? AND route_code = ? AND created_at > ?",
                (line["id"], r["code"], since),
            ).fetchone()["c"]
        last = _report_json(row)
        result.append({
            "id": line["id"],
            "name": line["name"],
            "color": line["color"],
            "stops": line.get("stops", []),
            "routes": routes,
            "status": last["status"],
            "status_label": last["status_label"],
            "route_code": row["route_code"] if row else None,
            "lat": last["lat"],
            "lng": last["lng"],
            "seconds_ago": last["seconds_ago"],
            "reporters": reporters,
        })
    return jsonify(result)


@app.route("/api/report", methods=["POST"])
def api_report():
    data = request.get_json(force=True) or {}
    line_id, lat, lng = data.get("line_id"), data.get("lat"), data.get("lng")
    route_code = data.get("route_code")
    status = data.get("status", "no_horario")
    line = next((l for l in LINES if l["id"] == line_id), None)
    if line is None:
        return jsonify({"error": "Linha inválida"}), 400
    codes = _route_codes(line)
    if codes and route_code not in codes:
        return jsonify({"error": "Escolha a rota (" + " ou ".join(sorted(codes)) + ")"}), 400
    if status not in STATUS_LABELS:
        return jsonify({"error": "Status inválido"}), 400
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return jsonify({"error": "Localização ausente"}), 400
    db = get_db()
    db.execute(
        "INSERT INTO reports (line_id, route_code, lat, lng, status, created_at) VALUES (?,?,?,?,?,?)",
        (line_id, route_code, lat, lng, status, time.time()),
    )
    db.commit()
    off = None
    r = next((x for x in line_routes(line) if x["code"] == route_code), None)
    if r and len(r["path"]) >= 2:
        off = round(_dist_to_path(r["path"], lat, lng)[0])
    return jsonify({"ok": True, "route_code": route_code, "off_route_m": off})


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
