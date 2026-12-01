"""쪽 영역 분류 — 쪽을 그림으로 그려 RapidLayout(PP-DocLayoutV3)으로 제목·그림·표·머리글 영역을 찾는다.

intent 2026-12-01 PDF변환품질개선 1단계. rapid-layout(Apache-2.0)은 이미 쓰는 onnxruntime 위에서 돈다.
패키지나 모델이 없으면 is_available() 이 False 이고 detect() 는 빈 목록을 돌려준다 —
호출부는 영역 분류 없이 기존 방식으로 변환한다(변환이 멈추지 않는다).

표본 실측(2026-12-01, 쪽당 약 0.5초): 흐름도·양식 그림은 image, 표는 table, 쪽 옆 탭 글자는
aside_text, 쪽 번호는 number, 장·절 제목은 doc_title·paragraph_title 로 나온다.
주의: RapidLayout(params=…) 로 넘기면 설정이 무시되고 기본 모델(pp_layout_cdla)이 뜬다. cfg= 로 넘긴다.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

# 영역 종류 묶음 — 모델 라벨을 변환기가 쓰는 뜻으로 묶는다
TITLE_KINDS = {"doc_title", "paragraph_title"}
FIGURE_KINDS = {"image", "chart", "figure"}
TABLE_KINDS = {"table"}
# 본문 흐름에서 빼는 영역: 머리글·바닥글·쪽 번호·쪽 옆 탭 글자
MARGIN_KINDS = {"header", "footer", "number", "aside_text", "header_image", "footer_image"}

_DPI = 110
_lock = threading.Lock()
_engine: Any = None
_failed = False


@dataclass(frozen=True)
class Region:
    kind: str                                   # 모델 라벨 (paragraph_title, image, table, header, …)
    rect: tuple[float, float, float, float]     # PDF 좌표(pt): x0, y0, x1, y1
    score: float

    def contains(self, x: float, y: float) -> bool:
        x0, y0, x1, y1 = self.rect
        return x0 <= x <= x1 and y0 <= y <= y1


def _get_engine():
    global _engine, _failed
    if _engine is not None or _failed:
        return _engine
    with _lock:
        if _engine is None and not _failed:
            try:
                from rapid_layout import ModelType, RapidLayout, RapidLayoutInput
                logging.getLogger("rapid_layout").setLevel(logging.WARNING)
                _engine = RapidLayout(cfg=RapidLayoutInput(model_type=ModelType.PP_DOC_LAYOUTV3))
            except Exception as e:  # 패키지 없음·모델 내려받기 실패
                _failed = True
                log.warning("영역 분류를 쓸 수 없습니다(rapid-layout): %s", e)
    return _engine


def is_available() -> bool:
    return _get_engine() is not None


def detect(page: Any) -> list[Region]:
    """PyMuPDF 쪽 → 영역 목록(PDF 좌표). 쓸 수 없으면 빈 목록."""
    engine = _get_engine()
    if engine is None:
        return []
    import numpy as np

    pix = page.get_pixmap(dpi=_DPI, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3][:, :, ::-1].copy()
    try:
        res = engine(img)
    except Exception as e:
        log.warning("영역 분류 실패(쪽 %s): %s", getattr(page, "number", "?"), e)
        return []
    scale = 72.0 / _DPI
    ox, oy = page.rect.x0, page.rect.y0
    regions = []
    for box, kind, score in zip(res.boxes or [], res.class_names or [], res.scores or []):
        x0, y0, x1, y1 = (float(v) * scale for v in box)
        regions.append(Region(str(kind), (x0 + ox, y0 + oy, x1 + ox, y1 + oy), float(score)))
    return regions
