"""生成 UTF-16 切片的跨端对账用例（Electron 侧测试读这份 JSON）。

用法（在仓库根执行）：

    .venv\\Scripts\\python.exe electron\\scripts\\gen-utf16-fixture.py

为什么这么做：偏移口径必须"逐字"一致，靠人手算期望值迟早会错
（第一版手写用例就把 (0,2) 的期望写错了）。这里直接用后端真实实现生成，
Electron 侧只负责对账。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from wenmo.core.text import utf16_len, utf16_slice  # noqa: E402

TEXTS = [
    "雨夜",
    "他把断剑放在桌上",
    "雨🌧夜",
    "a🌧b",
    "🌧",
    "「这不是你的剑。」他低声说🌧😀",
    "",
    "第一段\n第二段",
    "顾青抬头👀看了他一眼，认出了剑身上的「砚」字。",
]

ENDPOINTS = [0, 1, 2, 3, 4, 5, 6, 7, 9, 12, 20, 50]


def main() -> int:
    cases = []
    for text in TEXTS:
        for start in ENDPOINTS:
            for end in ENDPOINTS:
                cases.append(
                    {
                        "text": text,
                        "start": start,
                        "end": end,
                        "len": utf16_len(text),
                        "slice": utf16_slice(text, start, end),
                    }
                )
    out = ROOT / "electron" / "tests" / "fixtures" / "utf16-cases.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"cases": cases}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"写入 {out.relative_to(ROOT)}：{len(cases)} 个用例，{len(TEXTS)} 段文本")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
