"""subway-etl 파이프라인 — 순서대로 실행하고 검산을 통과할 때만 seed.sql을 만든다.

    python main.py

이 파일의 존재 이유는 **게이트**다. 중간 단계가 하나라도 실패하면 seed.sql을 만들지 않는다.
끊어진 그래프로 만든 SQL이 DB에 들어가면, 서비스는 조용히 이상한 후보를 추천하게 된다.
그럴 바엔 산출물이 아예 없는 편이 낫다.

STEP 1  시각표 파싱          → tier1_nodes.csv, tier1_edges.csv
STEP 2  노선정보 파싱        → tier2_edges_raw.csv, tier2_nodes_raw.csv
STEP 3  노드 통합 + 좌표     → station_nodes.csv
STEP 4  검산 · 보정 · 간선   → station_edges.csv   (연결성 검사 포함)
STEP 5  최종 검증 6케이스
        ↓ 전부 통과해야
        seed.sql
"""

from pathlib import Path

import pandas as pd

from etl import (step1_timetable, step2_lineinfo, step3_nodes, step4_validate,
                 step5_cases, viz)

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"

STEPS = [
    ("STEP 1  시각표 파싱 (Tier 1 실측)", step1_timetable.main),
    ("STEP 2  노선정보 파싱 (Tier 2 인접)", step2_lineinfo.main),
    ("STEP 3  노드 통합 + 좌표 부여", step3_nodes.main),
    ("STEP 4  검산 · 보정 · 연결성", step4_validate.main),
    ("STEP 5  최종 검증 6케이스", step5_cases.main),
]

DDL = """\
-- subway-etl 산출물. 재생성하려면 `python main.py`.
-- 노드 = (역, 노선) 쌍. 환승을 간선으로 표현하기 위해 역 하나를 노선 수만큼 쪼갠다.

DROP TABLE IF EXISTS station_edges;
DROP TABLE IF EXISTS station_nodes;

-- id는 이 파이프라인이 붙인 대리키다. 원본 데이터의 번호가 아니므로,
-- 원본으로 되짚을 수 있게 출처 코드 두 개를 함께 싣는다.
--   station_code   전국도시철도역사정보 표준데이터의 역번호 (전 노드 보유)
--                  없는 소수는 도시철도 노선정보의 정거장 코드로 채웠다
--   timetable_code 서울교통공사 열차운행시각표의 역사코드. 1~9호선 458개만 존재.
--                  '0150'처럼 앞이 0으로 채워진 문자열이라 INT로 쓰면 안 된다
CREATE TABLE station_nodes (
    id             INT PRIMARY KEY,
    station_name   VARCHAR(50)  NOT NULL,
    line_no        VARCHAR(30)  NOT NULL,
    station_code   VARCHAR(12),
    timetable_code CHAR(4),
    latitude       DECIMAL(10,7),
    longitude      DECIMAL(10,7),
    is_supported   BOOLEAN DEFAULT TRUE,
    INDEX idx_station_code (station_code),
    INDEX idx_timetable_code (timetable_code)
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE station_edges (
    id           BIGINT PRIMARY KEY AUTO_INCREMENT,
    from_node_id INT NOT NULL,
    to_node_id   INT NOT NULL,
    seconds      INT NOT NULL,              -- 분 아님, 초
    edge_type    VARCHAR(10) NOT NULL,      -- RIDE / TRANSFER
    source       VARCHAR(10) NOT NULL,      -- TIMETABLE / ESTIMATED / MANUAL
    INDEX idx_from (from_node_id),
    FOREIGN KEY (from_node_id) REFERENCES station_nodes(id),
    FOREIGN KEY (to_node_id)   REFERENCES station_nodes(id)
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

CHUNK = 200


def q(s) -> str:
    return "'" + str(s).replace("\\", "\\\\").replace("'", "''") + "'"


def insert_block(table: str, cols: list[str], rows: list[tuple]) -> str:
    out = []
    head = f"INSERT INTO {table} ({', '.join(cols)}) VALUES"
    for i in range(0, len(rows), CHUNK):
        vals = ",\n".join("  (" + ", ".join(r) + ")" for r in rows[i:i + CHUNK])
        out.append(f"{head}\n{vals};\n")
    return "\n".join(out)


def write_seed():
    nodes = pd.read_csv(OUT / "station_nodes.csv",
                        dtype={"id": str, "line_key": str,
                               "station_code": str, "timetable_code": str})
    edges = pd.read_csv(OUT / "station_edges.csv",
                        dtype={"from_node_id": str, "to_node_id": str})

    ids = nodes["id"].astype(int)
    if ids.duplicated().any():
        raise SystemExit("노드 ID가 INT로 바뀌면서 충돌한다 — TIER2_ID_START를 옮길 것")
    too_long = nodes.loc[nodes["line_key"].str.len() > 30, "line_key"]
    if len(too_long):
        raise SystemExit(f"line_no VARCHAR(30) 초과: {too_long.unique().tolist()}")

    node_rows = [
        (str(int(r.id)), q(r.station_name), q(r.line_key),
         q(r.station_code),
         q(r.timetable_code) if pd.notna(r.timetable_code) else "NULL",
         f"{r.lat:.7f}", f"{r.lon:.7f}", "TRUE")
        for r in nodes.itertuples()
    ]
    edge_rows = [
        (str(int(r.from_node_id)), str(int(r.to_node_id)), str(int(r.seconds)),
         q(r.edge_type), q(r.source))
        for r in edges.itertuples()
    ]

    sql = "\n".join([
        DDL,
        insert_block("station_nodes",
                     ["id", "station_name", "line_no", "station_code", "timetable_code",
                      "latitude", "longitude", "is_supported"],
                     node_rows),
        insert_block("station_edges",
                     ["from_node_id", "to_node_id", "seconds", "edge_type", "source"],
                     edge_rows),
    ])
    path = OUT / "seed.sql"
    path.write_text(sql, encoding="utf-8")
    size_kb = path.stat().st_size / 1024
    print(f"\n→ {path}  ({len(node_rows)} 노드 / {len(edge_rows)} 간선, {size_kb:.0f} KB)")


def main() -> int:
    OUT.mkdir(exist_ok=True)
    for title, fn in STEPS:
        print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")
        if not fn():
            print(f"\n🛑 {title} 실패 — seed.sql을 만들지 않고 멈춘다.")
            return 1

    print(f"\n{'=' * 72}\nseed.sql 생성\n{'=' * 72}")
    write_seed()

    # 검수용 노선도. 게이트 뒤라 실패해도 seed.sql은 이미 나와 있다.
    print(f"\n{'=' * 72}\n검수용 노선도\n{'=' * 72}")
    viz.main()

    print("\n🎉 전 단계 통과.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
