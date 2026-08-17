"""STEP 1 — 열차운행시각표 → Tier 1 실측 이동 간선.

이 프로젝트에서 가장 정확한 소스다. 424,264행에서 458개 노드와
약 454개(무방향) 구간의 실측 소요시간을 뽑는다.

핵심 아이디어
-------------
파일은 '역 기준'으로 정렬돼 있어서 열차의 경로가 흩어져 있다.
열차코드로 묶어 시간순 정렬하면 그 열차가 지나간 역 순서가 복원되고,
연속한 두 역이 곧 인접 구간이다.

주의한 것
---------
1. `열차코드`는 노선끼리 겹친다 (전체 고유 5,146 < 호선별 합 5,356).
   반드시 (호선, 방향, 열차코드)로 묶어야 서로 다른 노선의 열차가 섞이지 않는다.
2. `역사코드`는 앞이 0으로 채워진 문자열('0150')이다.
   dtype을 지정하지 않으면 150이 되어 이후 조인이 전부 깨진다.
3. 간선 가중치는 **도착 − 도착**이다. 인수인계 문서의 `도착 − 출발`은
   중간역 정차시간(중앙값 30초)이 빠져서 20개역 이동에 9.5분이 짧게 나온다.
   시발역은 도착시간이 비어 있으므로 그 자리만 출발시간으로 대체한다(= `key`).
4. `25:11:30` 같은 시각이 존재해 LocalTime/to_datetime 계열은 못 쓴다. 직접 초로 변환.
"""

import heapq
from collections import defaultdict
from pathlib import Path

import pandas as pd

from etl.normalize import norm_station

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "서울교통공사_서울 도시철도 열차운행시각표_20260616.csv"
OUT = ROOT / "output"

MIN_SAMPLES = 5     # 표본이 이보다 적은 구간은 임시열차/회송으로 보고 버린다
MAX_SEC = 600       # 인접 역 사이 10분 초과는 이상치 (역 하나 건너뛴 기록 등)
MAX_DETOUR = 1.5    # 우회 경로가 이 배율 안에 들어오면 역을 건너뛴 간선으로 본다


def to_sec(value) -> int:
    """'25:11:30' → 90690. 빈칸과 '00:00:00'은 -1.

    빈칸 자리에 `00:00:00`이 들어간 행이 26개 있다. 자정 정각에 정차하는 열차는 없고
    (자정 이후는 24:/25:로 적힌다) 값을 0초로 받으면 그 열차의 정렬이 통째로 망가지므로
    결측으로 본다.

    >>> to_sec("25:11:30")
    90690
    >>> to_sec("00:00:00")
    -1
    """
    s = str(value).strip()
    if s in ("", "nan", "NaT", "00:00:00"):
        return -1
    h, m, sec = s.split(":")
    return int(h) * 3600 + int(m) * 60 + int(sec)


def load_timetable() -> pd.DataFrame:
    """주중(DAY) · 완행(급행여부=0)만 남기고 시각을 초로 변환한다."""
    df = pd.read_csv(SRC, encoding="cp949", dtype={"역사코드": str, "열차코드": str})
    w = df[(df["주중주말"] == "DAY") & (df["급행여부"] == 0)].copy()

    w["arr"] = w["열차도착시간"].map(to_sec)
    w["dep"] = w["열차출발시간"].map(to_sec)
    # 시발역은 도착시간이 없다. 그 자리만 출발시간으로 대체 —
    # 정렬 기준이자 간선 가중치의 기준점이 된다.
    w["key"] = w["arr"].where(w["arr"] >= 0, w["dep"])
    return w


def build_ride_edges(w: pd.DataFrame) -> dict:
    """열차별 경로를 복원해 인접 구간의 소요시간 중앙값을 구한다."""
    samples = defaultdict(list)
    for _, g in w.groupby(["호선", "방향", "열차코드"]):
        rows = g.sort_values("key").to_dict("records")
        for cur, nxt in zip(rows, rows[1:]):
            sec = nxt["key"] - cur["key"]
            if 0 < sec <= MAX_SEC:
                samples[(cur["역사코드"], nxt["역사코드"])].append(sec)

    # 지연·이상치에 흔들리지 않도록 평균이 아닌 중앙값
    return {
        k: sorted(v)[len(v) // 2]
        for k, v in samples.items()
        if len(v) >= MIN_SAMPLES
    }


def drop_skip_edges(edges: dict, label) -> tuple[dict, list]:
    """중간역을 건너뛴 간선을 걸러낸다.

    막차 시간대 회송처럼 시발역·종착역만 기록된 열차가 있다. 5호선 열차 5951은
    기록이 '강동 출발 24:11 / 상일동 도착 24:20' 두 개뿐이라, 사이의 길동·굽은다리·
    명일·고덕을 건너뛴 간선이 생긴다. 이런 열차가 구간마다 15~20편씩 있어서
    표본 수 필터(MIN_SAMPLES)로는 안 걸러진다.

    판정: **그 간선을 빼고도 비슷한 시간에 갈 수 있으면 건너뛴 것이다.**
    실제로 재보면 건너뛴 간선은 우회 비율 1.06~1.28이고, 진짜 지선·순환 구간은
    3.0을 넘는다. 그 사이가 비어 있어서 경계가 명확하다.

    기록이 2개뿐인 정상 열차(금천구청~광명 셔틀)도 이 방식이면 살아남는다.
    우회 경로 자체가 없기 때문이다.
    """
    adj = defaultdict(list)
    for (a, b), sec in edges.items():
        adj[a].append((b, sec))

    def shortest_without(src, dst):
        dist = {src: 0}
        pq = [(0, src)]
        while pq:
            d, u = heapq.heappop(pq)
            if u == dst:
                return d
            if d > dist.get(u, 1 << 30):
                continue
            for v, w in adj[u]:
                if {u, v} == {src, dst}:      # 검사 대상 간선은 빼고 본다
                    continue
                if d + w < dist.get(v, 1 << 30):
                    dist[v] = d + w
                    heapq.heappush(pq, (d + w, v))
        return None

    dropped, kill = [], set()
    for (a, b), sec in list(edges.items()):
        if a >= b:
            continue
        alt = shortest_without(a, b)
        if alt is not None and alt <= sec * MAX_DETOUR:
            dropped.append((label(a), label(b), sec, alt))
            kill |= {(a, b), (b, a)}
    out = {k: v for k, v in edges.items() if k not in kill}
    return out, dropped


def symmetrize(edges: dict) -> tuple[dict, int]:
    """한 방향 표본만 있는 구간을 반대 방향에도 복사한다.

    실측상 454개 무방향 구간 중 8개 정도가 한쪽 방향 표본만 남는다
    (지선 편도 운행, 순환선 등). 그래프에서는 양방향 통행이 맞다.
    """
    out = dict(edges)
    added = 0
    for (a, b), sec in edges.items():
        if (b, a) not in out:
            out[(b, a)] = sec
            added += 1
    return out, added


def build_nodes(w: pd.DataFrame) -> pd.DataFrame:
    """역사코드 = (역, 노선) 쌍이므로 그대로 노드 PK로 쓴다."""
    nodes = (
        w[["역사코드", "역사명", "호선"]]
        .drop_duplicates("역사코드")
        .rename(columns={"역사코드": "id", "역사명": "station_name_raw", "호선": "line"})
        .sort_values("id")
        .reset_index(drop=True)
    )
    nodes["station_name"] = nodes["station_name_raw"].map(norm_station)
    return nodes[["id", "station_name", "station_name_raw", "line"]]


def main():
    OUT.mkdir(exist_ok=True)
    w = load_timetable()
    print(f"DAY · 완행 행수      : {len(w):,}")

    nodes = build_nodes(w)
    print(f"노드(역사코드)       : {len(nodes)}")

    edges = build_ride_edges(w)
    undirected = {tuple(sorted(k)) for k in edges}
    print(f"방향별 간선          : {len(edges)}")
    print(f"무방향 고유 구간     : {len(undirected)}   ← 성공 기준 454 ± 10")

    edges, added = symmetrize(edges)
    label = dict(zip(nodes["id"], nodes["station_name"] + "·" + nodes["line"].astype(str)))
    edges, skipped = drop_skip_edges(edges, lambda i: label[i])
    for a, b, sec, alt in skipped:
        print(f"  역 건너뛴 간선 제거  : {a} ↔ {b}  {sec}초 (우회 {alt}초, 비율 {alt/sec:.2f})")
    print(f"대칭 보정으로 추가   : {added}  → 최종 {len(edges)}")

    ride = pd.DataFrame(
        [(a, b, sec, "RIDE", "TIMETABLE") for (a, b), sec in sorted(edges.items())],
        columns=["from_node_id", "to_node_id", "seconds", "edge_type", "source"],
    )

    nodes.to_csv(OUT / "tier1_nodes.csv", index=False, encoding="utf-8-sig")
    ride.to_csv(OUT / "tier1_edges.csv", index=False, encoding="utf-8-sig")
    print(f"\n→ {OUT/'tier1_nodes.csv'}  ({len(nodes)}행)")
    print(f"→ {OUT/'tier1_edges.csv'}  ({len(ride)}행)")

    ok = 444 <= len(undirected) <= 464
    print("\n✅ STEP 1 통과" if ok else "\n❌ STEP 1 실패 — 무방향 구간 수가 기준 밖")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
