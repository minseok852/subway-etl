"""좌표 유틸 (공통).

좌표는 이 프로젝트에서 두 가지 일을 한다.
  1. 가짜 간선 판정 — 나열 순서로 만든 인접 쌍이 물리적으로 말이 되는가
  2. 소요시간 추정 — 시각표에 없는 구간의 거리를 뽑는다
"""

from math import asin, cos, radians, sin, sqrt

EARTH_KM = 6371.0


def haversine(lat1, lon1, lat2, lon2) -> float:
    """두 좌표 사이 대권거리 (km).

    >>> round(haversine(37.4979, 127.0276, 37.5000, 127.0364), 2)   # 강남~역삼
    0.81
    """
    lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_KM * asin(sqrt(a))


def max_spread_km(points) -> float:
    """좌표 목록이 얼마나 흩어져 있는지 (최대 쌍거리, km).

    같은 역명이 실제로 한 장소를 가리키는지 판정하는 데 쓴다.
    """
    pts = list(points)
    return max(
        (haversine(*p, *q) for i, p in enumerate(pts) for q in pts[i + 1:]),
        default=0.0,
    )


if __name__ == "__main__":
    import doctest

    doctest.testmod(verbose=True)
