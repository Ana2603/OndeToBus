"""
Regenera rotas_oficiais.json (traçado das rotas 002A e 002B) pelo OSRM.

Uso (num computador com internet):  python ferramentas/gerar_rotas.py

Como funciona: para cada rota há uma lista de PONTOS DE PASSAGEM, colocados em
cima das ruas por onde o ônibus passa (um ponto no meio de cada rua do
itinerário). O OSRM liga os pontos pelas ruas (respeitando mão única). Se um
trecho sair errado, mova/adicione um ponto no meio da rua certa e rode de novo.
Dica: ponha o ponto no MEIO da quadra, longe de esquinas, senão o OSRM pode
encaixá-lo na rua transversal.

As paradas têm posição aproximada; o script as "encosta" no traçado novo.
"""
import json
import math
import urllib.request
from pathlib import Path

OSRM = "https://router.project-osrm.org"
OUT = Path(__file__).resolve().parent.parent / "rotas_oficiais.json"

ROTAS = {
    "002A": {  # UFSM -> HCB
        "pontos": [
        (-30.01103, -52.94114),   # UFSM (início)
        (-30.01348, -52.93),   # Rodovia Taufik Germano
        (-30.01531, -52.92418),   # Rua Olímpia de Paula
        (-30.0171, -52.921),   # Rua Rodolfo R. G. Drews
        (-30.01812, -52.9196),   # Rua Gustavo Peixoto
        (-30.01892, -52.923),   # Rua Inácio Xavier
        (-30.0205, -52.9242),   # Rua Ana Francisca Rodrigues
        (-30.0214, -52.921),   # Rua São João
        (-30.02275, -52.91755),   # Av. Marcelo Gama (sentido centro)
        (-30.0352, -52.9135),   # Rua Bento Gonçalves
        (-30.03523, -52.90504),   # Rua Júlio de Castilhos
        (-30.0477, -52.8935),   # Rua Saldanha Marinho
        (-30.05183, -52.8904),   # Rua Tiradentes · HCB (fim)
        ],
        "paradas": [
        ("UFSM - Casa do Estudante", -30.01103, -52.94114),
        ("Rodovia Taufik Germano, 2825", -30.01042, -52.93898),
        ("Estrada da Ferreira, 1805", -30.013254, -52.932189),
        ("Rua Olímpia de Paula, 858", -30.016, -52.924048),
        ("Rua Rodolfo Ricardo Germano Drews, 567", -30.017336, -52.921777),
        ("Rua Gustavo Peixoto, 2373", -30.017682, -52.919678),
        ("Rua Inácio Xavier, 1229", -30.018753, -52.921974),
        ("Rua Olímpia de Paula, 245", -30.020505, -52.924095),
        ("Rua São João, 1436", -30.021626, -52.92234),
        ("Rua Alarico Ribeiro, 2519", -30.02205, -52.918874),
        ("Rua Marcelo Gama, 4403", -30.023511, -52.917401),
        ("Rua Marcelo Gama, 55", -30.034478, -52.914919),
        ("Rua Marechal Hermes, 173", -30.035062, -52.912411),
        ("Rua Bento Gonçalves, 325", -30.034478, -52.908953),
        ("Avenida Júlio de Castilhos, 963", -30.035516, -52.904491),
        ("Rua Senador Pinheiro Machado, 79", -30.03719, -52.901466),
        ("Avenida Júlio de Castilhos, 459", -30.038901, -52.898877),
        ("Travessa Francisco Gama, 22", -30.041536, -52.897254),
        ("Rua Saldanha Marinho, 1139", -30.042327, -52.896758),
        ("Rua Saldanha Marinho, 946", -30.044494, -52.895408),
        ("Rua Saldanha Marinho, 757", -30.045993, -52.894484),
        ("Rua Saldanha Marinho, 536", -30.047728, -52.893363),
        ("Rua Saldanha Marinho, 283", -30.049728, -52.892112),
        ("Rua Tiradentes, 872 (HCB)", -30.05183, -52.8904)
        ],
    },
    "002B": {  # HCB -> UFSM
        "pontos": [
        (-30.05183, -52.8904),   # Rua Tiradentes · HCB (início)
        (-30.0503, -52.8893),   # Rua Moron
        (-30.04933, -52.88943),   # Rua Conde de Porto Alegre
        (-30.04541, -52.8913),   # Rua 15 de Novembro
        (-30.04267, -52.89282),   # Rua Comendador Fontoura
        (-30.03535, -52.9028),   # Rua David Barcelos
        (-30.02999, -52.90792),   # Avenida Brasil
        (-30.01895, -52.91561),   # Rua Mário Godoy Ilha
        (-30.01667, -52.91611),   # Rua Mário Godoy Ilha (norte)
        (-30.01348, -52.93),   # Rodovia Taufik Germano
        (-30.01103, -52.94114),   # UFSM (fim)
        ],
        "paradas": [
        ("Rua Tiradentes, 872 (HCB)", -30.05183, -52.8904),
        ("Rua Moron, 656", -30.050314, -52.889302),
        ("Rua Conde de Porto Alegre, 1271", -30.049332, -52.889434),
        ("Rua Liberato Salzano Vieira da Cunha, 530", -30.046764, -52.890467),
        ("Rua Liberato Salzano Vieira da Cunha, 660", -30.045811, -52.891051),
        ("Rua Quinze de Novembro, 682", -30.045177, -52.891444),
        ("Rua Quinze de Novembro, 928", -30.04357, -52.892377),
        ("Rua Comendador Fontoura, 1016", -30.042767, -52.893032),
        ("Rua Marechal Floriano, 124", -30.042021, -52.894093),
        ("Rua David Barcelos, 190", -30.036962, -52.899799),
        ("Rua David Barcelos, 408", -30.035894, -52.901801),
        ("Rua David Barcelos, 704", -30.034469, -52.904436),
        ("Avenida Brasil, 446", -30.030502, -52.907806),
        ("Avenida Brasil, 745", -30.02803, -52.90836),
        ("Avenida Brasil, 988", -30.026002, -52.908832),
        ("Avenida Brasil, 1368", -30.023088, -52.909476),
        ("Avenida Brasil, 1450", -30.022382, -52.909637),
        ("Avenida Brasil, 1671", -30.020873, -52.909963),
        ("Rua Alarico Ribeiro, 1378", -30.020856, -52.911551),
        ("Rua Alarico Ribeiro, 2080", -30.021325, -52.914336),
        ("Rua Mário Godoy Ilha, 188", -30.019773, -52.91545),
        ("Rua Mário Godoy Ilha, 404", -30.017815, -52.915864),
        ("Rua Marcelo Gama, 5430", -30.014485, -52.919049),
        ("Rodovia Taufik Germano, 1374", -30.014336, -52.924288),
        ("Rodovia Taufik Germano, 2083", -30.013318, -52.93184),
        ("Rodovia Taufik Germano, 2863", -30.010304, -52.939051),
        ("UFSM", -30.010194, -52.941035),
        ("UFSM - Casa do Estudante", -30.01103, -52.94114)
        ],
    },
}


def osrm_route(pts):
    coords = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in pts)
    url = f"{OSRM}/route/v1/driving/{coords}?overview=full&geometries=geojson&steps=true"
    req = urllib.request.Request(url, headers={"User-Agent": "OndeToBus/1.0 (projeto academico)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        j = json.load(r)
    if j.get("code") != "Ok":
        raise SystemExit(f"OSRM respondeu {j.get('code')}: {j.get('message')}")
    route = j["routes"][0]
    path = [[round(la, 5), round(ln, 5)] for ln, la in route["geometry"]["coordinates"]]
    ruas = []
    for leg in route["legs"]:
        for st in leg["steps"]:
            nome = st.get("name") or "(sem nome)"
            if not ruas or ruas[-1] != nome:
                ruas.append(nome)
    return path, ruas, route["distance"]


def dedupe(p):
    out = [p[0]]
    for q in p[1:]:
        if q != out[-1]:
            out.append(q)
    return out


def snap(path, lat, lng):
    k = math.cos(math.radians(lat))
    best = (1e18, [lat, lng])
    for a, b in zip(path, path[1:]):
        ax, ay, bx, by = a[1] * k, a[0], b[1] * k, b[0]
        px, py = lng * k, lat
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy or 1e-12
        t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / l2))
        qx, qy = ax + vx * t, ay + vy * t
        d = math.hypot(px - qx, py - qy) * 111320
        if d < best[0]:
            best = (d, [round(qy, 6), round(qx / k, 6)])
    return best[1]


def main():
    out = {"_info": "Traçados oficiais da linha 02 (002A e 002B). Gerado por ferramentas/gerar_rotas.py "
                    "a partir do OSRM (OpenStreetMap). Paradas com posição aproximada."}
    for code, cfg in ROTAS.items():
        path, ruas, dist = osrm_route(cfg["pontos"])
        path = dedupe(path)
        stops = [{"name": n, "lat": s[0], "lng": s[1]} for n, la, ln in cfg["paradas"] for s in [snap(path, la, ln)]]
        out[code] = {"path": path, "stops": stops}
        print(f"{code}: {dist / 1000:.1f} km, {len(path)} pontos")
        print("   ruas: " + " → ".join(ruas))
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("gravado em", OUT)


if __name__ == "__main__":
    main()
