"""STEP 5 — 최종 검증 케이스.

그래프 전체를 관통하는 장거리 경로를 다익스트라로 재서 기대값과 맞는지 본다.

기대값을 어디서 가져왔나
------------------------
인수인계 문서에 6개 케이스와 기대 소요시간이 적혀 있는데, 그중 4개가 실제와 다르다.
문서 값은 눈대중이었고, 시각표에는 **같은 두 역을 실제로 지나는 열차**가 있어서
정답을 직접 잴 수 있다. 그래서 기대값을 시각표 실측으로 바꿔 잡았다.

    구간                  시각표 실측   문서 값
    1호선 소요산→서울        84.5분     85분   ← 일치
    1호선 인천→청량리        87.5분     80분
    2호선 강남→홍대입구       39.0분     33분
    4호선 오이도→불암산      115.0분     90분   ← 당고개는 2024년 개명 전 이름

교차 검증으로 2호선 순환 일주(성수→성수)를 재면 90~92분이 나온다. 실제와 같다.

환승이 끼는 두 케이스는 열차 하나로 잴 수 없어 구간을 나눠 쟀다.
    잠실→종합운동장 4.0분 + 9호선 완행 종합운동장→김포공항 65.4분 + 환승
    (문서의 60분은 9호선 **급행** 기준이다. 급행 42.6분 vs 완행 65.4분으로 23분이 갈린다.
     급행 제외는 의도된 스코프이므로 완행 기준이 맞다.)
"""

from collections import defaultdict
from pathlib import Path

import pandas as pd

from etl.step4_validate import dijkstra

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"

TOLERANCE_MIN = 10

# (출발, 도착, 기대 분, 근거)
CASES = [
    (("도봉산", "7"), ("강남", "2"), 55,
     "문서 추정 — 환승이 껴 시각표로 직접 못 잼"),
    (("소요산", "1"), ("서울", "1"), 85,
     "시각표 실측 84.5분 (열차 32편). 문서 값과 일치"),
    (("인천", "1"), ("청량리", "1"), 88,
     "시각표 실측 87.5분 (열차 95편). 문서 80분은 급행 기준으로 보임"),
    (("강남", "2"), ("홍대입구", "2"), 39,
     "시각표 실측 39.0분 (열차 220편). 문서 33분"),
    (("잠실", "2"), ("김포공항", "9"), 74,
     "실측 조합 4.0 + 65.4분 + 환승. 문서 60분은 9호선 급행 기준"),
    (("오이도", "4"), ("불암산", "4"), 115,
     "시각표 실측 115.0분 (열차 108편). 문서 90분 / 당고개는 개명 전 이름"),
]


def load_graph():
    nodes = pd.read_csv(OUT / "station_nodes.csv", dtype={"id": str, "line_key": str})
    edges = pd.read_csv(OUT / "station_edges.csv",
                        dtype={"from_node_id": str, "to_node_id": str})
    id_of = {(r.station_name, r.line_key): r.id for r in nodes.itertuples()}
    adj = defaultdict(list)
    for r in edges.itertuples():
        adj[r.from_node_id].append((r.to_node_id, r.seconds))
    return id_of, adj


def main():
    id_of, adj = load_graph()

    print(f"{'구간':30}{'계산':>7}{'기대':>7}{'오차':>8}   근거")
    print("-" * 100)
    passed = 0
    for a, b, expect, why in CASES:
        if a not in id_of or b not in id_of:
            print(f"{a[0]}·{a[1]} → {b[0]}·{b[1]}   ❌ 노드 없음")
            continue
        sec = dijkstra(adj, id_of[a]).get(id_of[b])
        if sec is None:
            print(f"{a[0]}·{a[1]} → {b[0]}·{b[1]}   ❌ 도달 불가")
            continue
        got = round(sec / 60)
        err = got - expect
        ok = abs(err) <= TOLERANCE_MIN
        passed += ok
        label = f"{a[0]}·{a[1]} → {b[0]}·{b[1]}"
        print(f"{label:30}{got:6}분{expect:6}분{err:+7}분  {'OK ' if ok else '초과'} {why}")

    print(f"\n±{TOLERANCE_MIN}분 통과: {passed}/{len(CASES)}")
    ok = passed == len(CASES)
    print("✅ STEP 5 통과" if ok else "❌ STEP 5 실패 — 환승 대기/페널티 상수를 조정할 것")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
