"""STEP 3 — 노드 통합 + 좌표 부여.

Tier 1은 `역사코드`로, Tier 2는 `역명`으로 역을 가리킨다. 하나로 합쳐야 한다.
통합 키는 **(정규화 역명, 노선키)** — 이게 곧 설계상의 '노드 = (역, 노선) 쌍'이다.

노선키를 쓰는 이유
------------------
노선정보 파일은 1호선을 4개 세그먼트(광역1호선·경부선·경인선·경원선)로 쪼개 놓았지만,
시각표에서는 전부 `호선=1`이다. 같은 노선키로 접으면

  - Tier 2의 1~9호선 역이 Tier 1 노드에 그대로 얹힌다 (실측 확인: 454개 전부 매칭)
  - 세그먼트 사이 이음새(서울역·청량리·구로↔구일)를 수동으로 이을 필요가 없다.
    시각표에 관통 열차의 실측 간선이 이미 들어 있기 때문이다
  - 같은 노선 안에서는 환승 페널티가 붙지 않는다 (경부↔경인 갈아타기는 환승이 아님)

좌표
----
역사정보 XLSX를 **(정규화 역명, 노선키)** 로 조인한다. 역명만으로 조인하면 안 된다 —
역사정보는 전국 데이터라 교대(서울/부산), 시청(서울/부산/대전/대구),
양평(5호선/경의중앙선)처럼 이름만 같은 다른 역이 섞여 좌표가 수십~수백 km 어긋난다.
(실제로 이 방식으로 먼저 만들었더니 '고속터미널→교대 232km' 같은 값이 나왔다.)

역번호로 조인하는 길도 있으나 두 파일의 자리수 표기가 달라(`D04`/`D004`, `201`/`0201`)
754개 중 291개가 실패한다. 노선키 조인이 더 확실하다.
"""

from pathlib import Path

import pandas as pd

from etl.geo import max_spread_km
from etl.manual_edges import GTX_A, MISSING_SECTIONS, SHARED_TRACK
from etl.normalize import norm_station

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "전체_도시철도역사정보_20260630.xlsx"
OUT = ROOT / "output"

# 노선정보의 노선명 → 노선키. 여기 없는 노선명은 이름 그대로 노선키가 된다.
LINE_MAP = {
    "수도권 광역철도 1호선": "1", "경부선": "1", "경인선": "1", "경원선": "1",
    "수도권 도시철도 2호선": "2",
    "수도권 광역철도 3호선": "3", "일산선": "3",
    "수도권 광역철도 4호선": "4", "안산·과천선": "4", "진접선": "4",
    "수도권 도시철도 5호선": "5",
    "수도권 도시철도 6호선": "6",
    "수도권 도시철도 7호선": "7", "도시철도 7호선": "7",   # 인천교통공사 부천~석남 구간
    "수도권 도시철도 8호선": "8", "수도권 전철 8호선": "8",  # 별내선
    "서울 도시철도 9호선": "9",
    "수인선": "수인분당선", "분당선": "수인분당선",          # 운행상 한 노선
}

# 역사정보 XLSX의 노선명 → 노선키. 노선정보와 표기가 또 다르다
# ('경의중앙선'/'경의·중앙선', '2호선'/'수도권 도시철도 2호선', '에버라인'/'수도권 경량도시철도 에버라인').
# **여기 없는 노선명은 수도권 밖으로 보고 버린다** — 부산·대구·광주·대전 역이
# 동명이역으로 섞여 들어오는 것을 막는 필터 역할을 겸한다.
COORD_LINE_MAP = {
    "1호선": "1", "경부선": "1", "경인선": "1", "경원선": "1",
    "장항선": "1",                                   # 경부선 연장 (봉명~신창)
    "2호선": "2",
    "3호선": "3", "일산선": "3",
    "4호선": "4", "안산과천선": "4", "진접선": "4",
    "5호선": "5",
    "6호선": "6",
    "7호선": "7", "도시철도 7호선": "7",
    "8호선": "8", "수도권 광역철도 8호선": "8",
    "서울 도시철도 9호선": "9", "수도권  도시철도 9호선": "9",   # 9호선은 두 이름으로 쪼개져 있다
    "수인선": "수인분당선", "분당선": "수인분당선",
    "경의중앙선": "경의·중앙선",
    "에버라인": "수도권 경량도시철도 에버라인",
    "우이신설선": "수도권 경량도시철도 우이신설선",
    "수도권 경량도시철도 신림선": "수도권 경량도시철도 신림선",
    "신분당선": "신분당선",
    "인천국제공항선": "인천국제공항선",
    "김포도시철도": "김포도시철도",
    "인천지하철 1호선": "인천지하철 1호선",
    "인천지하철 2호선": "인천지하철 2호선",
    "자기부상철도": "자기부상철도",
    "경강선": "경강선",
    "경춘선": "경춘선",
    "서해선": "서해선",
    "의정부": "의정부",
}

# 역사정보 XLSX의 좌표가 없거나 틀린 역. 항상 이 값으로 덮어쓴다.
#
# 오류를 찾은 방법: 시각표 실측 인접(= 실제로 열차가 다니는 구간)의 좌표 거리를 재서
# 0에 가깝거나 환산속도가 비현실적인 쌍을 골라냈다. 인접 관계를 좌표로 검사하는 게 아니라
# 반대로 **검증된 인접 관계로 좌표를 검사**한 것이다.
COORD_OVERRIDES = {
    # 서울 중랑구 양원역인데 영동선 양원역(경북 울진) 좌표가 들어가 있다.
    # 그대로 두면 망우→양원이 190km로 잡힌다. 앞뒤 망우·구리 중점으로 보간.
    ("양원", "경의·중앙선"): (37.601274, 127.117846),
    # 신용산과 좌표가 완전히 같다(0.014km). 같은 역인 경원선 이촌(1008)의 좌표를 쓴다.
    ("이촌", "4"): (37.522476, 126.973816),
    # 발산과 좌표가 완전히 같다(0.007km). 앞뒤 송정·발산 중점으로 보간.
    ("마곡", "5"): (37.559947, 126.824843),
}

TIER2_ID_START = 9001       # Tier 2에만 있는 역에 부여할 합성 ID
FALLBACK_SPREAD_KM = 2.0    # 역명 예비 좌표를 허용할 최대 산포


def line_key(line_name: str) -> str:
    return LINE_MAP.get(line_name, line_name)


def load_coords() -> pd.DataFrame:
    """(정규화 역명, 노선키) → 대표 좌표 + 표준데이터 역번호.

    같은 역이 노선별로 여러 행에 나오고 좌표가 소수점 아래에서 갈리므로 중앙값으로 접는다.
    수도권 밖 노선은 COORD_LINE_MAP에 없어서 여기서 걸러진다.

    역번호를 좌표와 **같은 자리에서** 함께 들고 나온다. 그래야 나중에
    "이 좌표가 어디서 왔나"를 코드만 보고 되짚을 수 있다.
    """
    st = pd.read_excel(SRC, dtype={"역번호": str})
    st["station_name"] = st["역사명"].map(norm_station)
    st["line_key"] = st["노선명"].map(COORD_LINE_MAP)
    st = st[st["line_key"].notna()]
    g = st.groupby(["station_name", "line_key"])
    out = g[["역위도", "역경도"]].median().rename(columns={"역위도": "lat", "역경도": "lon"})
    out["station_code"] = g["역번호"].first().str.strip()
    return out.reset_index()


def load_section_coords() -> pd.DataFrame:
    """MISSING_SECTIONS의 역들을 역사정보의 지정 노선명에서 찾아 좌표를 붙인다.

    노선정보에 없는 역이라 (역명, 노선키) 조인으로는 안 잡힌다. 어느 노선명 아래에
    실려 있는지를 `coords_from`에 명시해 두고 거기서만 가져온다.
    """
    st = pd.read_excel(SRC, dtype={"역번호": str})
    st["station_name"] = st["역사명"].map(norm_station)

    rows = []
    for entry in MISSING_SECTIONS:
        src = st[st["노선명"] == entry["coords_from"]]
        for name in entry["stations"]:
            hit = src[src["station_name"] == name]
            if len(hit):
                rows.append((name, entry["line_key"], hit["역위도"].median(),
                             hit["역경도"].median(), str(hit["역번호"].iloc[0]).strip()))
    return pd.DataFrame(rows,
                        columns=["station_name", "line_key", "lat", "lon", "station_code"])


def load_name_fallback() -> dict:
    """노선키 조인이 실패한 노드를 위한 역명 단위 예비 좌표.

    노선정보에만 있고 역사정보에는 다른 노선으로 실린 역이 있다
    (2호선 까치산은 역사정보에 5호선으로만 등재 — 물리적으로 같은 역이라 좌표도 같다).

    다만 역명만으로 좌표를 물려주면 양평(5호선/경의중앙선)처럼 수도권 안에서도
    50km 떨어진 동명이역을 잘못 이어붙인다. 그래서 **그 이름이 수도권에서
    한 장소로 특정될 때만**(좌표 산포 2km 이내) 예비값으로 쓴다.
    """
    st = pd.read_excel(SRC, dtype={"역번호": str})
    st["station_name"] = st["역사명"].map(norm_station)
    st = st[st["노선명"].map(COORD_LINE_MAP).notna()]

    out = {}
    for name, g in st.groupby("station_name"):
        pts = list(zip(g["역위도"], g["역경도"]))
        if max_spread_km(pts) <= FALLBACK_SPREAD_KM:
            out[name] = (g["역위도"].median(), g["역경도"].median(),
                         str(g["역번호"].iloc[0]).strip())
    return out


def build_nodes() -> pd.DataFrame:
    t1 = pd.read_csv(OUT / "tier1_nodes.csv", dtype={"id": str})
    t1["line_key"] = t1["line"].astype(str)
    t1["tier"] = 1
    # 시각표 역사코드는 zero-padded 문자열('0150')이다. id는 INT로 쓰이면서
    # 앞의 0이 날아가므로, 원본 코드를 따로 남겨 되짚을 수 있게 한다.
    t1["timetable_code"] = t1["id"]
    t1 = t1[["id", "station_name", "line_key", "tier", "timetable_code"]]

    e2 = pd.read_csv(OUT / "tier2_edges_raw.csv")
    e2["line_key"] = e2["line_name"].map(line_key)
    t2 = (
        pd.concat([
            e2[["from_name", "line_key"]].rename(columns={"from_name": "station_name"}),
            e2[["to_name", "line_key"]].rename(columns={"to_name": "station_name"}),
        ])
        .drop_duplicates()
        .sort_values(["line_key", "station_name"])
    )

    # 노선정보가 빠뜨린 역들을 채운다
    # - SHARED_TRACK   : 한쪽 노선에만 실어 둔 선로 공유 구간
    # - MISSING_SECTIONS: 연장·직결 구간 통째 누락
    extra = pd.DataFrame(
        [(s, e["line_key"]) for e in SHARED_TRACK for s in e["stations"]]
        + [(s, e["line_key"]) for e in MISSING_SECTIONS for s in e["stations"]]
        + [(s, GTX_A["line_key"]) for s in GTX_A["stations"]],
        columns=["station_name", "line_key"],
    )
    t2 = pd.concat([t2, extra]).drop_duplicates()

    have = set(zip(t1["station_name"], t1["line_key"]))
    new = t2[[k not in have for k in zip(t2["station_name"], t2["line_key"])]].copy()
    new["id"] = [str(TIER2_ID_START + i) for i in range(len(new))]
    new["tier"] = 2
    new["timetable_code"] = None

    cols = ["id", "station_name", "line_key", "tier", "timetable_code"]
    return pd.concat([t1, new[cols]], ignore_index=True)


def main():
    OUT.mkdir(exist_ok=True)
    nodes = build_nodes()
    # 누락 구간의 좌표를 먼저 얹는다. 같은 (역명, 노선키)가 본 표에도 있으면 본 표를 남긴다.
    coords = pd.concat([load_coords(), load_section_coords()]) \
               .drop_duplicates(["station_name", "line_key"], keep="first")

    nodes = nodes.merge(coords, on=["station_name", "line_key"], how="left")

    fallback = load_name_fallback()
    gap = nodes["lat"].isna()
    if gap.any():
        hit = nodes.loc[gap, "station_name"].map(lambda n: fallback.get(n))
        nodes.loc[gap, "lat"] = [p[0] if p else float("nan") for p in hit]
        nodes.loc[gap, "lon"] = [p[1] if p else float("nan") for p in hit]
        nodes.loc[gap, "station_code"] = [p[2] if p else None for p in hit]
        print(f"역명 예비 좌표로 보완  : {int(gap.sum() - nodes['lat'].isna().sum())}개")

    for (name, lk), (lat, lon) in COORD_OVERRIDES.items():
        hit = (nodes["station_name"] == name) & (nodes["line_key"] == lk)
        if not hit.any():
            raise SystemExit(f"COORD_OVERRIDES 대상 노드가 없다: {name}·{lk}")
        nodes.loc[hit, ["lat", "lon"]] = [lat, lon]
    print(f"좌표 수동 지정         : {len(COORD_OVERRIDES)}개")

    # 선로 공유 구간은 물리적으로 같은 승강장이다. 좌표를 빌려온 노선에서 그대로 복사해
    # 두 노드 사이 거리가 정확히 0이 되게 한다 (역사정보에 미세하게 다른 값이 실려 있어도).
    n_shared = 0
    for entry in SHARED_TRACK:
        for name in entry["stations"]:
            src = nodes[(nodes["station_name"] == name)
                        & (nodes["line_key"] == entry["borrows"])]
            if src.empty:
                raise SystemExit(f"선로 공유 원본 노드가 없다: {name}·{entry['borrows']}")
            hit = (nodes["station_name"] == name) & (nodes["line_key"] == entry["line_key"])
            nodes.loc[hit, ["lat", "lon"]] = src.iloc[0][["lat", "lon"]].values
            n_shared += 1
    print(f"선로 공유 좌표 복사    : {n_shared}개")

    # GTX-A는 도시철도 표준데이터에 없어서 좌표와 역번호를 manual_edges에서 직접 넣는다.
    for name, (code, lat, lon, _src) in GTX_A["stations"].items():
        hit = (nodes["station_name"] == name) & (nodes["line_key"] == GTX_A["line_key"])
        if not hit.any():
            raise SystemExit(f"GTX-A 노드가 없다: {name}")
        nodes.loc[hit, ["lat", "lon", "station_code"]] = [lat, lon, code]
    print(f"GTX-A 좌표·역번호      : {len(GTX_A['stations'])}개")

    # 표준데이터에 없는 노드는 노선정보의 정거장 코드로 메운다 (2호선 신정지선 까치산 등).
    raw = pd.read_csv(OUT / "tier2_nodes_raw.csv", dtype={"code": str})
    raw["line_key"] = raw["line_name"].map(line_key)
    fill = {(r.station_name, r.line_key): str(r.code).strip() for r in raw.itertuples()}
    gap = nodes["station_code"].isna()
    if gap.any():
        nodes.loc[gap, "station_code"] = [
            fill.get(k) for k in zip(nodes.loc[gap, "station_name"], nodes.loc[gap, "line_key"])]
        print(f"노선정보 코드로 보완   : {int(gap.sum() - nodes['station_code'].isna().sum())}개")

    print(f"노드 합계        : {len(nodes)}")
    print(f"  Tier 1 (실측)  : {(nodes['tier'] == 1).sum()}")
    print(f"  Tier 2 (추정)  : {(nodes['tier'] == 2).sum()}")
    print(f"노선키           : {nodes['line_key'].nunique()}개")

    miss = nodes[nodes["lat"].isna()]
    print(f"\n좌표 조인 실패   : {len(miss)}개   ← 0이어야 통과")
    if len(miss):
        print(miss[["id", "station_name", "line_key", "tier"]].to_string(index=False))

    nocode = nodes[nodes["station_code"].isna()]
    print(f"원본 코드 없음   : {len(nocode)}개   ← 0이어야 통과")
    if len(nocode):
        print(nocode[["id", "station_name", "line_key", "tier"]].to_string(index=False))

    nodes = nodes[["id", "station_name", "line_key", "tier",
                   "station_code", "timetable_code", "lat", "lon"]]
    nodes.to_csv(OUT / "station_nodes.csv", index=False, encoding="utf-8-sig")
    print(f"\n→ {OUT/'station_nodes.csv'}  ({len(nodes)}행)")

    ok = len(miss) == 0 and len(nocode) == 0
    print("\n✅ STEP 3 통과" if ok else "\n❌ STEP 3 실패 — 좌표 없는 노드는 하버사인 검산을 빠져나간다")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
