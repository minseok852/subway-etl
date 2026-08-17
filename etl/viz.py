"""검수용 노선도 HTML 생성.

`output/station_{nodes,edges}.csv`를 읽어 브라우저에서 열어볼 수 있는
단일 HTML 파일 하나를 만든다. 외부 라이브러리도, 인터넷도 필요 없다 —
데이터를 `viz_template.html` 안에 그대로 심는다.

    python -m etl.viz          # → output/graph_review.html

왜 필요한가
-----------
숫자로 하는 검사(연결성·검증 케이스)는 '이어져 있는가'는 잡아도
'제대로 이어졌는가'는 못 잡는다. 경의중앙선이 두 동강 난 것도 전체 연결성은
통과했고, 인천→수원 경로를 눈으로 따라가 보고서야 드러났다.
그래서 도식화하지 않고 **측정된 위경도 그대로** 그린다. 좌표가 틀리면 선이 튄다.

보기 세 가지
------------
  노선별  각 노선이 한 줄로 이어지는지 — 모양 검증
  출처별  실측(초록 실선) vs 추정(주황 점선)이 어디에 몰렸는지
  길이별  긴 구간을 붉게 — 역을 건너뛴 가짜 간선 후보
"""

import json
from pathlib import Path

import pandas as pd

from etl.geo import haversine

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
TEMPLATE = Path(__file__).with_name("viz_template.html")
TARGET = OUT / "graph_review.html"


def build_payload() -> dict:
    """HTML에 심을 최소 형태로 압축한다. 키 이름 대신 배열 위치로 저장해 파일을 줄인다.

    nodes: [역명, 노선키, 위도, 경도, tier]
    edges: [노드A, 노드B, 초, 종류(R/T), 출처(T/E/M/S), 직선km]
    """
    nodes = pd.read_csv(OUT / "station_nodes.csv", dtype={"id": str, "line_key": str})
    edges = pd.read_csv(OUT / "station_edges.csv",
                        dtype={"from_node_id": str, "to_node_id": str})

    pos = {r.id: i for i, r in enumerate(nodes.itertuples())}
    n = [[r.station_name, r.line_key, round(r.lat, 5), round(r.lon, 5), int(r.tier)]
         for r in nodes.itertuples()]

    seen, e = set(), []
    for r in edges.itertuples():
        a, b = pos[r.from_node_id], pos[r.to_node_id]
        key = (min(a, b), max(a, b))
        if key in seen:          # 그래프는 양방향이지만 그림은 한 번만 그린다
            continue
        seen.add(key)
        km = haversine(n[a][2], n[a][3], n[b][2], n[b][3])
        e.append([key[0], key[1], int(r.seconds), r.edge_type[0], r.source[0], round(km, 2)])

    return {"nodes": n, "edges": e}


def main():
    if not (OUT / "station_edges.csv").exists():
        print("❌ output/station_edges.csv가 없다. 먼저 python main.py를 돌릴 것")
        return False

    payload = build_payload()
    html = TEMPLATE.read_text(encoding="utf-8").replace(
        "__DATA__", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    TARGET.write_text(html, encoding="utf-8")

    print(f"노드 {len(payload['nodes'])} / 무방향 간선 {len(payload['edges'])}")
    print(f"→ {TARGET}  ({TARGET.stat().st_size / 1024:.0f} KB)  브라우저로 열면 된다")
    return True


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
