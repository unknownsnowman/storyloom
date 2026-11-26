"""一次性迁移脚本：把 novel-agent 的既有实现搬到 wenmo 的新包布局。

只做「搬运 + 导入路径改写」，不做语义修改；语义调整由后续手写完成。
这个脚本留在仓库里作为搬迁记录，不属于运行时依赖。
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT.parent / "novel-agent"
OUT = ROOT / "src" / "wenmo"

# (源相对路径, 目标相对路径)
FILES: list[tuple[str, str]] = [
    ("app/core/config.py", "core/config.py"),
    ("app/core/crypto.py", "core/crypto.py"),
    ("app/core/enums.py", "core/enums.py"),
    ("app/core/errors.py", "core/errors.py"),
    ("app/services/text.py", "core/text.py"),
    ("app/db/base.py", "storage/base.py"),
    ("app/db/session.py", "storage/session.py"),
    ("app/db/models/project.py", "storage/models/writing.py"),
    ("app/db/models/credential.py", "storage/models/model_config.py"),
    ("app/db/models/agent.py", "storage/models/agent.py"),
    ("app/db/models/__init__.py", "storage/models/__init__.py"),
    ("app/services/structure.py", "writing/structure.py"),
    ("app/services/chapters.py", "writing/chapters.py"),
    ("app/services/credentials.py", "models/credentials.py"),
    ("app/services/providers.py", "models/providers.py"),
    ("app/services/model_client.py", "models/client.py"),
    ("app/services/ssrf.py", "models/ssrf.py"),
    ("app/services/agent_runs.py", "agent/runs.py"),
    ("app/agent/intent.py", "agent/intent.py"),
    ("app/agent/authorization.py", "agent/authorization.py"),
    ("app/agent/loop.py", "agent/loop.py"),
    ("app/agent/events.py", "agent/events.py"),
    ("app/agent/tools/spec.py", "agent/tools/spec.py"),
    ("app/agent/tools/registry.py", "agent/tools/registry.py"),
    ("app/agent/tools/builtin.py", "agent/tools/builtin.py"),
    ("app/api/deps.py", "api/deps.py"),
    ("app/api/errors.py", "api/errors.py"),
    ("app/api/mappers.py", "api/mappers.py"),
    ("app/api/router.py", "api/router.py"),
    ("app/api/schemas/agent.py", "api/schemas/agent.py"),
    ("app/api/schemas/credentials.py", "api/schemas/credentials.py"),
    ("app/api/schemas/projects.py", "api/schemas/projects.py"),
    ("app/api/schemas/__init__.py", "api/schemas/__init__.py"),
    ("app/api/routes/agent.py", "api/routes/agent.py"),
    ("app/api/routes/chapters.py", "api/routes/chapters.py"),
    ("app/api/routes/projects.py", "api/routes/projects.py"),
    ("app/api/routes/settings.py", "api/routes/settings.py"),
    ("app/api/routes/volumes.py", "api/routes/volumes.py"),
    ("app/api/routes/__init__.py", "api/routes/__init__.py"),
    ("app/main.py", "api/app.py"),
    ("app/desktop/bridge.py", "desktop/bridge.py"),
    ("app/desktop/presentation.py", "desktop/presentation.py"),
    ("app/desktop/__init__.py", "desktop/__init__.py"),
    ("app/desktop/__main__.py", "desktop/__main__.py"),
    ("app/desktop/qt/agent_panel.py", "desktop/qt/agent_panel.py"),
    ("app/desktop/qt/app.py", "desktop/qt/app.py"),
    ("app/desktop/qt/editor_pane.py", "desktop/qt/editor_pane.py"),
    ("app/desktop/qt/main_window.py", "desktop/qt/main_window.py"),
    ("app/desktop/qt/run_worker.py", "desktop/qt/run_worker.py"),
    ("app/desktop/qt/settings_dialog.py", "desktop/qt/settings_dialog.py"),
    ("app/desktop/qt/style.py", "desktop/qt/style.py"),
    ("app/desktop/qt/tool_card.py", "desktop/qt/tool_card.py"),
    ("app/desktop/qt/__init__.py", "desktop/qt/__init__.py"),
]

# 顺序敏感：先长后短
IMPORTS: list[tuple[str, str]] = [
    ("app.db.models.project", "wenmo.storage.models.writing"),
    ("app.db.models.credential", "wenmo.storage.models.model_config"),
    ("app.db.models.agent", "wenmo.storage.models.agent"),
    ("app.db.models", "wenmo.storage.models"),
    ("app.db.base", "wenmo.storage.base"),
    ("app.db.session", "wenmo.storage.session"),
    ("app.services.structure", "wenmo.writing.structure"),
    ("app.services.chapters", "wenmo.writing.chapters"),
    ("app.services.text", "wenmo.core.text"),
    ("app.services.credentials", "wenmo.models.credentials"),
    ("app.services.providers", "wenmo.models.providers"),
    ("app.services.model_client", "wenmo.models.client"),
    ("app.services.ssrf", "wenmo.models.ssrf"),
    ("app.services.agent_runs", "wenmo.agent.runs"),
    ("app.services", "wenmo.services"),
    ("app.agent", "wenmo.agent"),
    ("app.api", "wenmo.api"),
    ("app.desktop", "wenmo.desktop"),
    ("app.core", "wenmo.core"),
    ("app.main", "wenmo.api.app"),
    ("app/", "@APP_SLASH@"),
]


def rewrite(text: str) -> str:
    for old, new in IMPORTS:
        text = re.sub(rf"\b{re.escape(old)}\b", new, text)
    # 迁移脚本里出现过 "app/xxx" 的相对路径引用（注释/f-string），恢复成 wenmo/
    return text.replace("@APP_SLASH@", "wenmo/")


def main() -> None:
    copied = 0
    for src_rel, dst_rel in FILES:
        src = SRC / src_rel
        dst = OUT / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix == ".py":
            dst.write_text(rewrite(src.read_text(encoding="utf-8")), encoding="utf-8")
        else:
            shutil.copy2(src, dst)
        copied += 1
    print(f"copied {copied} files -> {OUT}")


if __name__ == "__main__":
    main()
