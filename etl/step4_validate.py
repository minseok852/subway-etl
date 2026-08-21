"""STEP 4 — 검산 · 보정 · 간선 완성.

여기서 하는 일
  1. Tier 1 우선 — 1~9호선은 시각표 실측만 쓰고 Tier 2 후보는 통째로 버린다
  2. 가짜 간선 제거 + 수동 간선 추가 (manual_edges.py)
  3. 굴곡계수를 실측으로 피팅해 나머지 구간의 소요시간을 추정한다
  4. 환승 간선 생성
  5. 연결성 검사 — 도달 불가 노드가 0이어야 통과

왜 1~9호선 Tier 2를 통째로 버리는가
------------------------------------
노선정보의 나열 순서에는 가짜 간선이 섞여 있는데(하남검단산→둔촌동, 독산→광명,
서동탄→세마, 구산→새절 …), 하버사인으로는 이걸 안정적으로 못 가른다.
6호선 구산→새절은 거리가 정상이라 어떤 거리 검사에도 안 걸리고,
반대로 경춘선·경강선의 5~8km 구간은 멀쩡한데 걸린다.

그런데 이 노선들은 시각표에 **실제 열차 운행 기록**이 있다. 확인해 보니
Tier 2의 1~9호선 역 454개가 전부 Tier 1 노드에 들어 있다. 즉 버려도 잃는 게 없다.
가짜 간선 문제의 대부분이 판정 없이 사라진다.
"""

import heapq
import re
from collections import defaultdict
from pathlib import Path

import pandas as pd

from etl.geo import haversine
from etl.manual_edges import (BRANCH_WAIT, DROP_EDGES, GTX_A, MANUAL_EDGES,
                              MANUAL_TRANSFERS, MISSING_SECTIONS, SHARED_TRACK,
                              SPLIT_LINES)
from etl.normalize import norm_station
from etl.step3_nodes import line_key

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
DIST_CSV = ROOT / "data" / "서울교통공사 역간거리 및 소요시간_240810.csv"
TRANSFER_CSV = ROOT / "data" / "서울교통공사_환승역거리 소요시간 정보_20250331.csv"

TIER1_LINES = set("123456789")

# 표정속도 (km/h, 정차시간 포함). 1~8호선 실측에서 역산한 중앙값이 42.
SPEED_KMH = {
    "경의·중앙선": 50, "경춘선": 50, "수인분당선": 50, "경강선": 50, "서해선": 50,
    "신분당선": 55, "인천국제공항선": 55,
    "GTX-A": 100,
    "수도권 경량도시철도 신림선": 30,
    "수도권 경량도시철도 에버라인": 30,
    "수도권 경량도시철도 우이신설선": 30,
    "김포도시철도": 30, "의정부": 30, "자기부상철도": 30,
}
DEFAULT_SPEED_KMH = 42

# 평시 배차간격(분). 환승 대기는 이 값의 절반으로 잡는다.
# 거리보다 이쪽이 오차가 크다 — 경의중앙선 대기를 3분으로 잡으면 후보 순위가 뒤집힌다.
HEADWAY_MIN = {
    "2": 3, "5": 4, "7": 4,
    "경의·중앙선": 15, "경춘선": 20, "수인분당선": 8,
    "신분당선": 6, "인천국제공항선": 10, "서해선": 12, "경강선": 12,
    "GTX-A": 15,
}
DEFAULT_HEADWAY_MIN = 5

TRANSFER_PENALTY_SEC = 180   # 심리적 페널티. "40분 무환승 > 35분 2환승" 선호를 반영
DEFAULT_WALK_SEC = 120       # 환승 도보시간 실측이 없을 때
WALK_SPEED_MS = 1.2          # 환승역거리 CSV가 쓰는 보행속도. 실측 137쌍에서 역산해도 1.20
MIN_FIT_KM = 1.0             # 굴곡계수 피팅에 쓸 최소 직선거리

# 환승은 '역명이 같은 노드 쌍'으로 만드는데, 이름만 같고 실제로는 딴 곳인 역이 있다.
# 양평은 5호선(서울 영등포)과 경의중앙선(경기 양평군)이 53km 떨어져 있다.
# 걸어갈 수 없는 거리면 환승이 아니다.
MAX_TRANSFER_KM = 1.0

# 환승역거리 CSV의 `환승노선` 표기 → 노선키
TRANSFER_LINE_MAP = {
    **{f"{i}호선": str(i) for i in range(1, 10)},
    "공항철도": "인천국제공항선", "경의중앙선": "경의·중앙선",
    "수인분당선": "수인분당선", "분당선": "수인분당선", "수인선": "수인분당선",
    "신분당선": "신분당선", "경춘선": "경춘선", "서해선": "서해선",
    "우이신설선": "수도권 경량도시철도 우이신설선",
    "신림선": "수도권 경량도시철도 신림선",
    "김포골드라인": "김포도시철도", "인천1호선": "인천지하철 1호선",
    "인천2호선": "인천지하철 2호선", "의정부경전철": "의정부",
    "경원선": "1", "국철": "1",   # 둘 다 시각표에서는 호선=1로 들어와 있다
}

START_NODE = ("강남", "2")   # 연결성 검사 기준점


def mmss_to_sec(v) -> int:
    s = str(v).strip()
    if not re.fullmatch(r"\d+:\d{2}", s):
        return -1
    m, sec = s.split(":")
    return int(m) * 60 + int(sec)


# ---------------------------------------------------------------- 굴곡계수

def fit_detour_factor(coord_of) -> float:
    """실측 역간거리 ÷ 직선거리의 중앙값.

    선로는 직선이 아니므로 하버사인 거리에 이 계수를 곱해야 실제 이동거리가 된다.
    '왜 1.25인가'를 데이터로 답하기 위해 상수로 박지 않고 매번 피팅한다.
    역간거리 CSV(1~8호선 실측 km)와 좌표를 역명으로 조인해서 구한다.

    표본을 두 번 거른다.
      - 비율이 0.5~2.0 밖이면 버린다. 역간거리 CSV에도 지선을 이어붙인 자리가 있어
        (신설동→도림천, 하남검단산→둔촌동, 시청→용답) 비율이 0.07까지 떨어진다.
      - 직선거리 1km 미만도 버린다. 좌표는 역 중심점이고 실측 km는 0.1 단위 반올림이라,
        짧은 구간에서는 이 노이즈가 비율을 지배해 1 미만(물리적으로 불가능)이 대량 나온다.

    이렇게 재면 계수는 1.03 근처다. 인수인계 문서가 예상한 1.15~1.30보다 훨씬 낮은데,
    서울 지하철은 역과 역 사이가 거의 직선이기 때문이다. 찍지 말고 재라는 게 이래서다.
    """
    df = pd.read_csv(DIST_CSV, encoding="cp949")
    df["nm"] = df["역명"].map(norm_station)

    ratios = []
    prev_line, prev_name = None, None
    for r in df.itertuples():
        line, name, km = str(r.호선), r.nm, getattr(r, "_5")   # '역간거리(km)'
        if prev_line == line and pd.notna(km) and km > 0:
            a, b = coord_of.get((prev_name, line)), coord_of.get((name, line))
            if a and b:
                straight = haversine(*a, *b)
                if straight >= MIN_FIT_KM and 0.5 < km / straight < 2.0:
                    ratios.append(km / straight)
        prev_line, prev_name = line, name

    ratios.sort()
    return ratios[len(ratios) // 2], len(ratios)


# ---------------------------------------------------------------- 환승 도보시간

def load_walk_times() -> dict:
    """(정규화 역명, 노선키A, 노선키B) → 도보 초. 양방향 대칭으로 담는다."""
    df = pd.read_csv(TRANSFER_CSV, encoding="cp949")
    out, unmapped = {}, set()
    for r in df.itertuples():
        a = str(r.호선).replace("호선", "").strip()
        b = TRANSFER_LINE_MAP.get(str(r.환승노선).strip())
        if b is None:
            unmapped.add(str(r.환승노선).strip())
            continue
        sec = mmss_to_sec(r.환승소요시간)
        if sec <= 0:
            continue
        name = norm_station(r.환승역명)
        out[(name, a, b)] = sec
        out[(name, b, a)] = sec
    if unmapped:
        print(f"  환승 CSV 미매핑 노선표기: {sorted(unmapped)}")
    return out


# ---------------------------------------------------------------- 다익스트라

def dijkstra(adj: dict, start):
    dist = {start: 0}
    pq = [(0, start)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, 1 << 30):
            continue
        for v, w in adj.get(u, ()):
            nd = d + w
            if nd < dist.get(v, 1 << 30):
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    return dist


def line_components(nodes, edges, key_of):
    """노선마다, 그 노선의 이동 간선만으로 한 덩어리가 되는지 본다.

    전체 연결성 검사(도달 불가 0)는 이걸 못 잡는다. 노선이 두 조각으로 갈라져 있어도
    환승으로 우회하면 '도달 가능'이 되기 때문이다.
    실제로 경의중앙선이 두 조각(용산~회기 누락)이었는데도 전체 검사는 통과했었다.
    """
    adj = defaultdict(list)
    for (a, b), (_s, etype, _src) in edges.items():
        if etype == "RIDE" and key_of[a][1] == key_of[b][1]:
            adj[a].append(b)

    split = {}
    for line, g in nodes.groupby("line_key"):
        ids, seen, comps = set(g["id"]), set(), []
        for start in ids:
            if start in seen:
                continue
            stack, comp = [start], {start}
            seen.add(start)
            while stack:
                for v in adj[stack.pop()]:
                    if v in ids and v not in seen:
                        seen.add(v)
                        comp.add(v)
                        stack.append(v)
            comps.append(comp)
        expected = SPLIT_LINES.get(line, (1, ""))[0]
        if len(comps) != expected:
            split[line] = sorted(comps, key=len, reverse=True)
    return split


def main():
    nodes = pd.read_csv(OUT / "station_nodes.csv", dtype={"id": str, "line_key": str})
    key_of = {r.id: (r.station_name, r.line_key) for r in nodes.itertuples()}
    id_of = {v: k for k, v in key_of.items()}
    coord_of = {(r.station_name, r.line_key): (r.lat, r.lon) for r in nodes.itertuples()}

    edges = {}   # (from_id, to_id) -> (seconds, edge_type, source)

    def put_directed(a_key, b_key, sec, etype, source):
        a, b = id_of.get(a_key), id_of.get(b_key)
        if a is None or b is None:
            raise SystemExit(f"없는 노드를 잇으려 한다: {a_key} / {b_key}")
        edges[(a, b)] = (max(int(round(sec)), 30), etype, source)

    def put(a_key, b_key, sec, etype, source):
        put_directed(a_key, b_key, sec, etype, source)
        put_directed(b_key, a_key, sec, etype, source)

    def wait_sec(lk):
        """그 노선 열차를 기다리는 시간 = 배차간격의 절반."""
        return HEADWAY_MIN.get(lk, DEFAULT_HEADWAY_MIN) * 60 / 2

    def walk_sec(measured, km):
        """환승 도보시간. 실측이 있으면 실측, 없으면 기본값과 좌표 추정 중 큰 쪽.

        환승역거리 CSV는 서울교통공사 관할(1~8호선 위주)만 담고 있어서,
        코레일·공항철도·민자 노선 환승 40%가 실측 없이 기본값 120초를 쓴다.
        그런데 그중 15쌍은 좌표상 150m 넘게 떨어져 있다 — 120초로는 걸어갈 수 없는 거리다
        (신촌 2호선↔경의중앙선 701m, 서울역 경의중앙↔공항철도 435m …).

        좌표거리로 도보시간을 '예측'하지는 않는다. 실측 137쌍과 대조해 보면
        상관계수가 0.66이고 비율이 0.11~3.87배로 흩어져서 개별 예측에는 못 쓴다.
        대신 **하한으로만** 쓴다. 짧은 구간은 기존 기본값을 그대로 두고,
        확실히 먼 구간만 올린다. 오차가 '실제보다 길게' 나오는 안전한 방향이다.
        """
        if measured is not None:
            return measured
        return max(DEFAULT_WALK_SEC, km * 1000 / WALK_SPEED_MS)

    # 1) Tier 1 — 시각표 실측
    t1 = pd.read_csv(OUT / "tier1_edges.csv", dtype={"from_node_id": str, "to_node_id": str})
    for r in t1.itertuples():
        edges[(r.from_node_id, r.to_node_id)] = (int(r.seconds), "RIDE", "TIMETABLE")
    print(f"Tier 1 실측 간선        : {len(edges)}")

    # 2) Tier 2 — 1~9호선은 버리고, 가짜 간선도 제거
    t2 = pd.read_csv(OUT / "tier2_edges_raw.csv")
    t2["lk"] = t2["line_name"].map(line_key)
    before = len(t2)
    t2 = t2[~t2["lk"].isin(TIER1_LINES)]
    print(f"Tier 2 후보 {before} → 1~9호선 제외 후 {len(t2)}")

    drop = {(lk, frozenset((a, b))) for lk, a, b in DROP_EDGES}
    keep = [r for r in t2.itertuples()
            if (r.lk, frozenset((r.from_name, r.to_name))) not in drop]
    print(f"가짜 간선 제거          : {len(t2) - len(keep)}건  → {len(keep)}")

    # 3) 굴곡계수 피팅 후 소요시간 추정
    detour, n_fit = fit_detour_factor(coord_of)
    print(f"굴곡계수(피팅)          : {detour:.3f}   (표본 {n_fit}구간)")

    for r in keep:
        a, b = (r.from_name, r.lk), (r.to_name, r.lk)
        km = haversine(*coord_of[a], *coord_of[b]) * detour
        speed = SPEED_KMH.get(r.lk, DEFAULT_SPEED_KMH)
        put(a, b, km / speed * 3600, "RIDE", "ESTIMATED")

    # 4) 수동 간선
    for lka, na, lkb, nb, sec, _why in MANUAL_EDGES:
        put((na, lka), (nb, lkb), sec, "RIDE", "MANUAL")
    print(f"수동 간선 추가          : {len(MANUAL_EDGES)}건")

    # 5) 노선정보가 통째로 빠뜨린 구간 — 역사정보에서 가져온 역들을 순서대로 잇는다
    def estimate(a_key, b_key, lk):
        km = haversine(*coord_of[a_key], *coord_of[b_key]) * detour
        put(a_key, b_key, km / SPEED_KMH.get(lk, DEFAULT_SPEED_KMH) * 3600,
            "RIDE", "ESTIMATED")

    n_missing = 0
    for entry in MISSING_SECTIONS:
        lk, sts = entry["line_key"], entry["stations"]
        for s1, s2 in zip(sts, sts[1:]):
            estimate((s1, lk), (s2, lk), lk)
            n_missing += 1
    print(f"누락 구간 복원          : {n_missing}간선 "
          f"({len(MISSING_SECTIONS)}개 구간, {sum(len(e['stations']) for e in MISSING_SECTIONS)}역)")

    # 5-2) GTX-A — 표준데이터에 없어서 manual_edges의 정의로 직접 깐다.
    #      서울역~수서는 삼성역 미개통이라 잇지 않는다. segments가 두 덩어리인 이유다.
    gtx_lk = GTX_A["line_key"]
    n_gtx = 0
    for seg in GTX_A["segments"]:
        for s1, s2 in zip(seg, seg[1:]):
            km = haversine(*coord_of[(s1, gtx_lk)], *coord_of[(s2, gtx_lk)]) * detour
            put((s1, gtx_lk), (s2, gtx_lk),
                km / GTX_A["speed_kmh"] * 3600, "RIDE", "GTX")
            n_gtx += 1
    print(f"GTX-A 간선              : {n_gtx}개 ({len(GTX_A['segments'])}개 구간 분리 운행)")

    # 6) 선로 공유 구간
    # 이동시간은 같은 선로를 쓰는 노선의 시각표 실측을 그대로 빌린다. 추정보다 정확하다.
    same_platform = set()
    n_ride, n_conn = 0, 0
    for entry in SHARED_TRACK:
        lk, src, sts = entry["line_key"], entry["borrows"], entry["stations"]
        for s1, s2 in zip(sts, sts[1:]):
            base = edges.get((id_of[(s1, src)], id_of[(s2, src)]))
            if base is None:
                raise SystemExit(f"빌려올 실측 간선이 없다: {s1}~{s2} ({src}호선)")
            put((s1, lk), (s2, lk), base[0], "RIDE", "SHARED")
            n_ride += 1
        for outer, inner in entry["connects"]:
            estimate((outer, lk), (inner, lk), lk)
            n_conn += 1
        for s in sts:
            same_platform |= {(s, src, lk), (s, lk, src)}
    if SHARED_TRACK:
        print(f"선로 공유 구간          : 실측 차용 {n_ride}간선 + 양끝 접속 {n_conn}간선")

    # 7) 환승 간선 — 정규화 역명이 같고 노선이 다른 노드 쌍
    walk = load_walk_times()
    by_name = defaultdict(list)
    for (name, lk) in coord_of:
        by_name[name].append(lk)

    n_transfer, n_measured = 0, 0
    rejected = []
    pairs = [(nm, a, b) for nm, lks in by_name.items()
             for i, a in enumerate(sorted(lks)) for b in sorted(lks)[i + 1:]]
    for nm, a, b in pairs:
        if (nm, a, b) in same_platform:
            continue          # 같은 승강장이라 아래에서 따로 만든다
        km = haversine(*coord_of[(nm, a)], *coord_of[(nm, b)])
        if km > MAX_TRANSFER_KM:
            rejected.append((nm, a, b, km))
            continue
        w = walk.get((nm, a, b))
        n_measured += w is not None
        if gtx_lk in (a, b):
            # 대심도라 좌표로는 못 잡는다. 보수적인 상수를 쓴다.
            sec = GTX_A["transfer_walk_sec"] + wait_sec(b) + TRANSFER_PENALTY_SEC
            put((nm, a), (nm, b), sec, "TRANSFER", "GTX")
        else:
            put((nm, a), (nm, b),
                walk_sec(w, km) + wait_sec(b) + TRANSFER_PENALTY_SEC,
                "TRANSFER", "TIMETABLE" if w is not None else "ESTIMATED")
        n_transfer += 1
    for lka, na, lkb, nb, w in MANUAL_TRANSFERS:
        put((na, lka), (nb, lkb), w + TRANSFER_PENALTY_SEC, "TRANSFER", "MANUAL")
        n_transfer += 1
    print(f"환승 간선               : {n_transfer}쌍 (도보 실측 {n_measured} / 기본값 {n_transfer - n_measured})")
    for nm, a, b, km in rejected:
        print(f"  이름만 같아 제외      : {nm}·{a} ↔ {nm}·{b}  ({km:.1f}km 떨어짐)")

    # 같은 승강장 환승 — 걷지 않고 심리적 부담도 없다. 갈아탈 열차 대기만 든다.
    # 방향에 따라 기다리는 열차가 달라서 비대칭이다
    # (4호선 → 수인분당선은 배차 8분이라 240초, 반대는 4호선 배차 5분이라 150초).
    n_same = 0
    for entry in SHARED_TRACK:
        lk, src = entry["line_key"], entry["borrows"]
        for s in entry["stations"]:
            put_directed((s, src), (s, lk), wait_sec(lk), "TRANSFER", "SHARED")
            put_directed((s, lk), (s, src), wait_sec(src), "TRANSFER", "SHARED")
            n_same += 1
    if n_same:
        print(f"같은 승강장 환승        : {n_same}쌍 (도보 0, 페널티 0, 대기만)")

    # 6) 연결성 검사
    adj = defaultdict(list)
    for (a, b), (sec, _t, _s) in edges.items():
        adj[a].append((b, sec))
    reach = dijkstra(adj, id_of[START_NODE])
    unreachable = [key_of[i] for i in nodes["id"] if i not in reach]

    # 8) 셔틀 전용 구간의 대기시간 — 기존 이동시간에 더한다
    for lk, a, b, wait_ab, wait_ba, _why in BRANCH_WAIT:
        i, j = id_of[(a, lk)], id_of[(b, lk)]
        if (i, j) not in edges:
            raise SystemExit(f"BRANCH_WAIT 대상 간선이 없다: {a}~{b} ({lk})")
        ride = edges[(i, j)][0]
        for u, v, wait in ((i, j, wait_ab), (j, i, wait_ba)):
            sec, etype, _src = edges[(u, v)]
            edges[(u, v)] = (sec + wait, etype, "TIMETABLE")
        print(f"셔틀 대기 반영          : {a}↔{b}({lk})  이동 {ride}초 + 대기 "
              f"{wait_ab}/{wait_ba}초 → {ride + wait_ab}/{ride + wait_ba}초")

    split = line_components(nodes, edges, key_of)

    print(f"\n간선 합계(방향별)       : {len(edges)}")
    print(f"쪼개진 노선             : {len(split)}   ← 0이어야 통과")
    for line, comps in split.items():
        print(f"  ❌ {line}: {len(comps)}조각")
        for c in comps:
            names = sorted(key_of[i][0] for i in c)
            print(f"       {len(c):3}역: {', '.join(names[:8])}{' …' if len(names) > 8 else ''}")
    print(f"도달 불가 노드          : {len(unreachable)}   ← 0이어야 통과")
    if unreachable:
        by_line = defaultdict(list)
        for nm, lk in unreachable:
            by_line[lk].append(nm)
        for lk, names in sorted(by_line.items()):
            print(f"  [{lk}] {len(names)}개: {', '.join(names[:12])}{' …' if len(names) > 12 else ''}")

    df = pd.DataFrame(
        [(a, b, s, t, src) for (a, b), (s, t, src) in sorted(edges.items())],
        columns=["from_node_id", "to_node_id", "seconds", "edge_type", "source"],
    )
    df.to_csv(OUT / "station_edges.csv", index=False, encoding="utf-8-sig")
    print(f"\n→ {OUT/'station_edges.csv'}  ({len(df)}행)")
    print(df.groupby(["edge_type", "source"]).size().to_string())

    ok = not unreachable and not split
    print("\n✅ STEP 4 통과" if ok else "\n❌ STEP 4 실패 — 위 목록이 곧 수동으로 이어야 할 곳이다")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
