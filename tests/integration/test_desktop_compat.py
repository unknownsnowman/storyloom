"""双端数据兼容（E5）：Qt 桌面客户端与 Electron 动作表读写**同一份数据**。

为什么这条值得单独测：两个前端各自解析后端 JSON，字段名/修订语义/UTF-16 区间只要有一边
理解错，就会出现"Qt 里能看、Electron 里空白"这种最难查的问题。这里让
**Qt 自己的客户端代码**（`wenmo.desktop.client.ApiClient` 的真实解析逻辑）和
**Electron 动作表用的那几条路径**（真值来自 `electron/tests/fixtures/api-contract.json`）
交替读写同一章，互相核对。

做法说明：Qt 客户端的 HTTP 层被换成进程内的 `TestClient`（同一个 FastAPI 应用、
同一个开发库），这样既跑了它的解析代码，又不必真的起一个监听端口的服务。
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.integration.support import make_chapter, make_project
from wenmo.desktop.client import ApiClient, _decode

FIXTURE = pathlib.Path(__file__).resolve().parents[2] / "electron" / "tests" / "fixtures" / "api-contract.json"


def fixture_paths() -> dict[str, str]:
    """Electron 动作 → 后端路径（真值来自 Electron 侧的契约夹具）。"""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    paths: dict[str, str] = {}
    for call in data["calls"]:
        action = call["action"]
        if action not in paths and call["path_template"]:
            paths[action] = call["path_template"]
    return paths


def patch_to_testclient(qt: ApiClient, client: TestClient) -> None:
    """把 Qt 客户端的传输层换成进程内 TestClient（保留它的解析逻辑）。"""

    def transport(method: str, path: str, **kwargs: Any) -> Any:
        # Qt 客户端的路径都相对 `/api`，TestClient 需要完整路径；
        # 解码仍走它自己的 `_decode`（含非 2xx → ApiError 的转换），这样测的是真实行为
        response = client.request(method, f"/api{path}", **kwargs)
        return _decode(response)

    qt._request = transport  # type: ignore[method-assign]  # 测试内替换传输层，故意不引入新抽象


def test_electron_writes_and_qt_reads_the_same_revision(client: TestClient, created_projects: list[str]) -> None:
    paths = fixture_paths()
    assert {"chapters.get", "chapters.save", "chapters.revisions"} <= set(paths)

    project = make_project(client, created_projects, title="双端兼容作品")
    chapter = make_chapter(client, project["id"], title="第一章 双端", content="第一版：雨夜。\n")

    # Electron 侧按契约夹具的路径再写一版（模拟作者在 Electron 里保存）
    save_path = paths["chapters.save"].format(chapterId=chapter["id"])
    written = client.put(save_path, json={"content": "第二版：雨停之前。\n", "expected_revision": 1})
    assert written.status_code == 200, written.text
    assert written.json()["current_revision"] == 2

    # Qt 客户端读同一章：必须拿到 Electron 刚写的内容与修订号
    qt = ApiClient()
    patch_to_testclient(qt, client)
    try:
        seen = qt.chapter(chapter["id"])
        assert seen["content"] == "第二版：雨停之前。\n"
        assert seen["current_revision"] == 2
        revisions = qt.revisions(chapter["id"])
        # 后端按"新的在前"返回；两端都依赖这个顺序（界面直接渲染列表，不再排序）
        assert [row["revision"] for row in revisions][:2] == [2, 1]
    finally:
        qt.close()


def test_qt_writes_and_electron_reads_the_same_revision(client: TestClient, created_projects: list[str]) -> None:
    paths = fixture_paths()
    project = make_project(client, created_projects, title="双端兼容作品二")
    chapter = make_chapter(client, project["id"], title="第一章 反向", content="起点。\n")

    qt = ApiClient()
    patch_to_testclient(qt, client)
    try:
        # Qt 侧保存（走它自己的 save_content：expected_revision + 冲突错误处理）
        saved = qt.save_content(chapter["id"], "Qt 写的：灯又灭了。\n", expected_revision=1)
        assert saved["current_revision"] == 2
    finally:
        qt.close()

    # Electron 侧按动作表读：字段名与语义要和 `contract.test.ts` 钉的一致
    read = client.get(paths["chapters.get"].format(chapterId=chapter["id"]))
    assert read.status_code == 200, read.text
    body = read.json()
    for field in ("id", "title", "current_revision", "status", "content", "word_count", "finalized_revision"):
        assert field in body, f"chapters.get 少了 {field}（Electron 依赖这个字段）"
    assert body["content"] == "Qt 写的：灯又灭了。\n"
    assert body["current_revision"] == 2


def test_qt_conflict_semantics_match_electron_contract(client: TestClient, created_projects: list[str]) -> None:
    """两端对"修订过期"的理解必须一致：都是 409 且带当前修订。"""
    paths = fixture_paths()
    project = make_project(client, created_projects, title="双端冲突作品")
    chapter = make_chapter(client, project["id"], title="第一章 冲突", content="第一版。\n")

    stale = client.put(
        paths["chapters.save"].format(chapterId=chapter["id"]),
        json={"content": "过期的一版。\n", "expected_revision": 0},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "STALE_REVISION"
    assert stale.json()["context"]["current_revision"] == 1

    qt = ApiClient()
    patch_to_testclient(qt, client)
    try:
        with pytest.raises(Exception) as raised:
            qt.save_content(chapter["id"], "同样过期的一版。\n", expected_revision=0)
        # Qt 客户端把非 2xx 转成 ApiError；关键是它认得出来这是冲突而不是崩溃
        assert "STALE_REVISION" in str(raised.value)
    finally:
        qt.close()


def test_utf16_offsets_are_shared_by_both_sides(client: TestClient, created_projects: list[str]) -> None:
    """正文的 UTF-16 口径必须一致：Qt 存进去的字，Electron 按码元偏移切出来的是同一段。"""
    from wenmo.core.text import utf16_len, utf16_slice

    paths = fixture_paths()
    project = make_project(client, created_projects, title="双端 UTF-16 作品")
    text = "他说：「走。」🙂 然后转身。\n"
    chapter = make_chapter(client, project["id"], title="第一章 口径", content="起点。\n")

    qt = ApiClient()
    patch_to_testclient(qt, client)
    try:
        saved = qt.save_content(chapter["id"], text, expected_revision=1)
        assert saved["current_revision"] == 2
    finally:
        qt.close()

    body = client.get(paths["chapters.get"].format(chapterId=chapter["id"])).json()
    assert body["content"] == text, "正文往返必须一字不差（含 emoji）"

    # emoji 在 UTF-16 里是 2 个码元：两端都按码元算偏移，不能按 Unicode 码点算
    emoji_index = text.index("🙂")
    assert utf16_len(text[:emoji_index]) == emoji_index  # emoji 之前的都是 BMP 字符
    assert utf16_len(text) == len(text) + 1  # 只多了代理对那 1 个码元
    start = text.index("走")
    end = emoji_index + 2
    assert utf16_slice(text, start, end) == text[start:emoji_index] + "🙂"
    # 切在代理对中间要向外取整到完整字符，而不是切出半个 emoji
    assert utf16_slice(text, emoji_index, emoji_index + 1) == "🙂"
