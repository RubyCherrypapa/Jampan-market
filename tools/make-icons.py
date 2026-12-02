#!/usr/bin/env python3
"""좌판장터 PWA 아이콘 생성 — assets/icon.svg 에서 PNG 4종을 렌더링합니다.

  python3 tools/make-icons.py            # icons/*.png 재생성
  (resvg_py 필요: pip install resvg-py)

· icon-192 / icon-512 : purpose "any"  — 낱개 정사각(안드로이드가 알아서 모서리를 깎습니다)
· icon-maskable-512   : purpose "maskable" — 안전 영역(가운데 76%) 안에 그림을 줄여 배치
· apple-touch-icon    : 180x180, iOS 홈화면(투명 없이 꽉 찬 사각)
"""
import re
import sys
from pathlib import Path

import resvg_py

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "icon.svg"
OUT = ROOT / "icons"

# maskable: 가운데 76% 안에 그림을 넣고 배경은 화면 끝까지 채웁니다.
MASK_SCALE = 0.76


def render(svg: str, size: int) -> bytes:
    return resvg_py.svg_to_bytes(svg_string=svg, width=size, height=size)


def maskable_svg(svg: str) -> str:
    m = re.search(r'(<g id="art">)(.*?)(\n  </g>)', svg, re.S)
    if not m:
        raise SystemExit("assets/icon.svg 안에 <g id=\"art\">...</g> 를 찾지 못했습니다.")
    inner = m.group(2)
    scaled = (
        f'{m.group(1)}\n    <g transform="translate(256 256) scale({MASK_SCALE}) translate(-256 -256)">'
        f'{inner}\n    </g>{m.group(3)}'
    )
    return svg[: m.start()] + scaled + svg[m.end():]


def main() -> None:
    svg = SRC.read_text(encoding="utf-8")
    OUT.mkdir(exist_ok=True)
    jobs = [
        ("icon-192.png", svg, 192),
        ("icon-512.png", svg, 512),
        ("icon-maskable-512.png", maskable_svg(svg), 512),
        ("apple-touch-icon.png", svg, 180),
    ]
    for name, source, size in jobs:
        data = render(source, size)
        (OUT / name).write_bytes(data)
        print(f"{name}  {size}x{size}  {len(data):,} bytes")


if __name__ == "__main__":
    sys.exit(main())
