"""STEP 2 — 노선정보 XLSX → Tier 2 인접 관계.

시각표(Tier 1)가 못 덮는 노선(신분당선·공항철도·경의중앙선·인천1·2호선 등)의
'어느 역과 어느 역이 붙어 있는가'를 여기서 얻는다. 소요시간은 아직 없다 —
STEP 4에서 좌표를 붙이고 STEP 5에서 추정한다.

핵심: `정거장구성` 문자열의 **나열 순서가 물리적 역 순서**다.
역번호로 정렬하면 안 된다 (결번·지선·내림차순 노선이 섞여 있다).

주의한 것
---------
1. **구분자가 노선마다 다르다.** 대부분 `,`인데 신분당선과 별내선은 `+`를 쓴다.
   `,`로만 자르면 신분당선 16개 역이 통째로 노드 하나가 되어 노선이 조용히 사라진다.
2. 항목 형식은 `코드-역명`인데 코드에 하이픈이 들어간다 (`211-1-용답`).
   앞에서 자르면 깨지므로 `rsplit('-', 1)`로 뒤에서 한 번만 자른다.
3. 노선번호가 유일하지 않다 (I4101=광역1호선/경부선, S1107=서울/인천 7호선,
   I28K1=수인선/분당선). 세그먼트 ID는 **행 인덱스**로 준다.
4. 나열 순서에는 가짜 간선이 섞여 있다. 지선을 본선 뒤에 이어붙였기 때문이다
   (경의중앙선의 `서울 → 중랑`, 경부선의 `독산 → 광명` 등).
   여기서는 걸러내지 않는다 — STEP 5의 하버사인 검산이 그 역할이다.
"""

import re
from pathlib import Path

import pandas as pd

from etl.normalize import norm_station

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "전체_도시철도노선정보_20260630.xlsx"
OUT = ROOT / "output"

# 수도권이 아닌 노선 — 이 프로젝트 범위 밖
EXCLUDE_OPERATORS = {
    "광주교통공사", "대구교통공사", "대전교통공사",
    "부산교통공사", "부산-김해경전철㈜",
}
EXCLUDE_LINES = {"동해선", "대경선"}

# 구분자가 ','인 노선과 '+'인 노선이 섞여 있다
SPLIT = re.compile(r"[,+]")


def parse_stations(raw: str) -> list[tuple[str, str]]:
    """'1873-고색역, 1874-오목천역' → [('1873','고색'), ('1874','오목천')]

    >>> parse_stations("D04-신사+D05-논현")
    [('D04', '신사'), ('D05', '논현')]
    >>> parse_stations("211-1-용답,211-2-신답")
    [('211-1', '용답'), ('211-2', '신답')]
    """
    out = []
    for item in SPLIT.split(str(raw)):
        item = item.strip().strip('"').strip()
        if not item or "-" not in item:
            continue
        code, name = item.rsplit("-", 1)   # 코드에 하이픈이 있으므로 뒤에서 한 번만
        out.append((code.strip(), norm_station(name)))
    return out


def load_segments() -> pd.DataFrame:
    df = pd.read_excel(SRC)
    keep = ~df["운영기관명"].isin(EXCLUDE_OPERATORS) & ~df["노선명"].isin(EXCLUDE_LINES)
    seg = df[keep].reset_index(drop=True).copy()
    seg["seg_id"] = seg.index                    # 노선번호가 중복이므로 행 인덱스로
    seg["line_name"] = seg["노선명"].str.replace(r"\s+", " ", regex=True).str.strip()
    seg["stations"] = seg["정거장구성"].map(parse_stations)
    return seg


def build_edges(seg: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for r in seg.itertuples():
        st = r.stations
        for i, ((c1, n1), (c2, n2)) in enumerate(zip(st, st[1:])):
            rows.append((r.seg_id, r.line_name, i, c1, n1, c2, n2))
    return pd.DataFrame(
        rows,
        columns=["seg_id", "line_name", "seq", "from_code", "from_name", "to_code", "to_name"],
    )


def main():
    OUT.mkdir(exist_ok=True)
    seg = load_segments()
    edges = build_edges(seg)

    print(f"수도권 세그먼트 : {len(seg)}개   ← 성공 기준 35")
    print(f"인접 간선(후보) : {len(edges)}개")
    print(f"고유 역명       : {len(set(edges['from_name']) | set(edges['to_name']))}개\n")

    print("세그먼트별 역 수:")
    for r in seg.itertuples():
        print(f"  [{r.노선번호:6}] {r.line_name:22} {len(r.stations):3}역  ({r.운영기관명})")

    # '+' 구분자를 놓치면 여기서 1역으로 찍힌다. 가장 중요한 검사.
    sinbundang = seg[seg["line_name"] == "신분당선"]
    n = len(sinbundang.iloc[0]["stations"]) if len(sinbundang) else 0
    print(f"\n신분당선 역 수 : {n}   ← '+' 구분자 확인용, 16이어야 정상")

    nodes = (
        pd.concat([
            edges[["seg_id", "line_name", "from_code", "from_name"]]
                .rename(columns={"from_code": "code", "from_name": "station_name"}),
            edges[["seg_id", "line_name", "to_code", "to_name"]]
                .rename(columns={"to_code": "code", "to_name": "station_name"}),
        ])
        .drop_duplicates(["seg_id", "code"])
        .sort_values(["seg_id", "code"])
    )

    edges.to_csv(OUT / "tier2_edges_raw.csv", index=False, encoding="utf-8-sig")
    nodes.to_csv(OUT / "tier2_nodes_raw.csv", index=False, encoding="utf-8-sig")
    print(f"\n→ {OUT/'tier2_edges_raw.csv'}  ({len(edges)}행)")
    print(f"→ {OUT/'tier2_nodes_raw.csv'}  ({len(nodes)}행)")

    ok = len(seg) == 35 and n == 16
    print("\n✅ STEP 2 통과" if ok else "\n❌ STEP 2 실패 — 세그먼트 수 또는 신분당선 역 수 이상")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
