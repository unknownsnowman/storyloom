"""作品 / 卷 / 章 的结构读写。

序号策略（V-10 要求 `global_index` 连续）：

- 卷 `order_index`：作品内从 **1** 起递增（卷只追加）
- 章 `order_index`：卷内从 **1** 起递增
- 章 `global_index`：**全书阅读顺序的稠密序号**，即
  `前面各卷章数之和 + 本卷内位置`，恒等于 1..N 的一个排列

为什么 `global_index` 不能简单取 `max+1`：
往"中间的卷"追加一章时，它的阅读位置在前面的卷之后，但 `max+1` 会把它排到
全书最末——于是目录树（按卷序 → 章序呈现）与 `global_index` 两个顺序互相打架。
所以这里先按 `max+1` 插入一个**不冲突的临时值**，再判断阅读位置是否等于它；
不等则按 `(卷 order_index, 章 order_index)` 全文重编号（两阶段写负数中转，
绕开 `uq_chapters_project_global_index` 的瞬时冲突）。只在"中间插入"时发生，
末尾追加零成本。

所有 `max+1` 与重编号都在**锁住作品行**（`SELECT ... FOR UPDATE`）之后进行，
否则并发请求会算出同一个序号撞唯一约束。

正文不在 `chapters` 上——`chapters.current_revision` 只是指针，
内容在 `chapter_revisions`（见 `wenmo/services/chapters.py`）。这里的 `ChapterNode`
把"章 + 当前版本"合成一个读模型，供目录树与详情复用。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError, not_found, volume_not_found
from wenmo.storage.models.agent import AgentRun, AgentSession
from wenmo.storage.models.jobs import Job, JobStatus
from wenmo.storage.models.writing import Chapter, ChapterRevision, Project, Volume

# 作品还没有任何卷时，新建章节会落进这个自动创建的卷
DEFAULT_VOLUME_TITLE = "第一卷"


def delete_project(session: Session, project_id: uuid.UUID) -> None:
    project = session.scalar(select(Project).where(Project.id == project_id).with_for_update())
    if project is None:
        raise not_found("作品", str(project_id))
    active_job = session.scalar(select(Job.id).where(
        Job.project_id == project_id, Job.status.in_((JobStatus.pending, JobStatus.running, JobStatus.needs_review))
    ).limit(1))
    active_run = session.scalar(select(AgentRun.id).join(AgentSession).where(
        AgentSession.project_id == project_id, AgentRun.ended_at.is_(None)
    ).limit(1))
    if active_job or active_run:
        raise ApiError(409, "PROJECT_BUSY", "作品还有进行中的任务或会话运行，请结束后再删除")
    session.execute(delete(Job).where(Job.project_id == project_id))
    session.delete(project)
    session.commit()


@dataclass(frozen=True)
class ChapterNode:
    """章 + 当前版本（`current` 为 None 表示尚无正文，即 revision=0）。"""

    chapter: Chapter
    current: ChapterRevision | None

    @property
    def word_count(self) -> int:
        return self.current.word_count if self.current is not None else 0

    @property
    def content(self) -> str:
        return self.current.content if self.current is not None else ""

    @property
    def content_hash(self) -> str:
        return self.current.content_hash if self.current is not None else ""


@dataclass(frozen=True)
class ProjectTreeData:
    """目录树读模型：卷按 `order_index`，章按 `global_index`。"""

    project: Project
    volumes: list[Volume]
    chapters_by_volume: dict[uuid.UUID, list[ChapterNode]]
    chapter_count: int
    total_word_count: int


# ---------------------------------------------------------------- 作品


def create_project(session: Session, *, title: str, description: str = "") -> Project:
    project = Project(title=title, description=description)
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


def list_projects(session: Session) -> list[Project]:
    return list(session.scalars(select(Project).order_by(Project.created_at.desc(), Project.id)).all())


def get_project(session: Session, project_id: uuid.UUID) -> Project:
    project = session.scalars(select(Project).where(Project.id == project_id)).first()
    if project is None:
        raise not_found("作品", project_id)
    return project


def _lock_project(session: Session, project_id: uuid.UUID) -> Project:
    """锁作品行，串行化"往同一作品里追加卷/章"的操作。"""
    project = session.execute(select(Project).where(Project.id == project_id).with_for_update()).scalar_one_or_none()
    if project is None:
        raise not_found("作品", project_id)
    return project


# ---------------------------------------------------------------- 卷


def list_volumes(session: Session, project_id: uuid.UUID) -> list[Volume]:
    return list(
        session.scalars(select(Volume).where(Volume.project_id == project_id).order_by(Volume.order_index)).all()
    )


def create_volume(session: Session, *, project_id: uuid.UUID, title: str) -> Volume:
    project = _lock_project(session, project_id)
    max_order = session.execute(
        select(func.coalesce(func.max(Volume.order_index), 0)).where(Volume.project_id == project.id)
    ).scalar_one()
    volume = Volume(project_id=project.id, title=title, order_index=int(max_order) + 1)
    session.add(volume)
    session.commit()
    session.refresh(volume)
    return volume


# ---------------------------------------------------------------- 章


def _resolve_volume(session: Session, project: Project, volume_id: uuid.UUID | None) -> Volume:
    if volume_id is not None:
        volume = session.scalars(select(Volume).where(Volume.id == volume_id, Volume.project_id == project.id)).first()
        if volume is None:
            raise volume_not_found(volume_id, project.id)
        return volume

    first = session.scalars(
        select(Volume).where(Volume.project_id == project.id).order_by(Volume.order_index).limit(1)
    ).first()
    if first is not None:
        return first

    # 作品还没有卷：自动建"第一卷"，避免 A2（章必属卷）与最小可用路径冲突
    volume = Volume(project_id=project.id, title=DEFAULT_VOLUME_TITLE, order_index=1)
    session.add(volume)
    session.flush()
    return volume


def create_chapter(
    session: Session,
    *,
    project_id: uuid.UUID,
    title: str,
    volume_id: uuid.UUID | None = None,
) -> ChapterNode:
    project = _lock_project(session, project_id)
    volume = _resolve_volume(session, project, volume_id)

    max_global = session.execute(
        select(func.coalesce(func.max(Chapter.global_index), 0)).where(Chapter.project_id == project.id)
    ).scalar_one()
    max_volume_order = session.execute(
        select(func.coalesce(func.max(Chapter.order_index), 0)).where(Chapter.volume_id == volume.id)
    ).scalar_one()
    order_index = int(max_volume_order) + 1
    # 先占一个不冲突的临时序号（全书末尾），再按阅读顺序校正
    placeholder = int(max_global) + 1

    chapter = Chapter(
        project_id=project.id,
        volume_id=volume.id,
        title=title,
        order_index=order_index,
        global_index=placeholder,
    )
    session.add(chapter)
    session.flush()

    if _reading_position(session, project.id, volume=volume, order_index=order_index) != placeholder:
        # 插到了中间的卷：全书序号需要整体重排，否则目录树与 global_index 打架
        _renumber_global_index(session, project.id)

    session.commit()
    session.refresh(chapter)
    return ChapterNode(chapter=chapter, current=None)


def _reading_position(session: Session, project_id: uuid.UUID, *, volume: Volume, order_index: int) -> int:
    """这一章在全书阅读顺序中的位置 = 前面各卷的章数之和 + 卷内位置。"""
    preceding = session.execute(
        select(func.count())
        .select_from(Chapter)
        .join(Volume, Volume.id == Chapter.volume_id)
        .where(Chapter.project_id == project_id, Volume.order_index < volume.order_index)
    ).scalar_one()
    return int(preceding) + order_index


def _renumber_global_index(session: Session, project_id: uuid.UUID) -> None:
    """按 (卷 order_index, 章 order_index) 把全书重编号为 1..N。

    两阶段写：先全部改成负数，再写回 1..N。否则逐行更新会与
    `uq_chapters_project_global_index` 撞在中间态上。
    """
    volume_order = {
        volume.id: volume.order_index
        for volume in session.scalars(select(Volume).where(Volume.project_id == project_id)).all()
    }
    chapters = list(session.scalars(select(Chapter).where(Chapter.project_id == project_id)).all())
    chapters.sort(key=lambda item: (volume_order.get(item.volume_id, 0), item.order_index))

    for chapter in chapters:
        chapter.global_index = -chapter.global_index
    session.flush()

    for position, chapter in enumerate(chapters, start=1):
        chapter.global_index = position
    session.flush()


def _current_revisions(session: Session, chapters: list[Chapter]) -> dict[tuple[uuid.UUID, int], ChapterRevision]:
    """一次查出这批章节的当前版本（避免 N+1）。"""
    keys = [(chapter.id, chapter.current_revision) for chapter in chapters if chapter.current_revision > 0]
    if not keys:
        return {}
    revisions = session.scalars(
        select(ChapterRevision).where(tuple_(ChapterRevision.chapter_id, ChapterRevision.revision).in_(keys))
    ).all()
    return {(revision.chapter_id, revision.revision): revision for revision in revisions}


def _nodes(session: Session, chapters: list[Chapter]) -> list[ChapterNode]:
    current = _current_revisions(session, chapters)
    return [
        ChapterNode(chapter=chapter, current=current.get((chapter.id, chapter.current_revision)))
        for chapter in chapters
    ]


def list_chapter_nodes(session: Session, project_id: uuid.UUID) -> list[ChapterNode]:
    chapters = list(
        session.scalars(select(Chapter).where(Chapter.project_id == project_id).order_by(Chapter.global_index)).all()
    )
    return _nodes(session, chapters)


def get_chapter_node(session: Session, chapter_id: uuid.UUID) -> ChapterNode:
    chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
    if chapter is None:
        raise not_found("章节", chapter_id)
    return _nodes(session, [chapter])[0]


def project_tree(session: Session, project_id: uuid.UUID) -> ProjectTreeData:
    project = get_project(session, project_id)
    volumes = list_volumes(session, project_id)
    nodes = list_chapter_nodes(session, project_id)

    chapters_by_volume: dict[uuid.UUID, list[ChapterNode]] = {volume.id: [] for volume in volumes}
    for node in nodes:
        chapters_by_volume.setdefault(node.chapter.volume_id, []).append(node)

    return ProjectTreeData(
        project=project,
        volumes=volumes,
        chapters_by_volume=chapters_by_volume,
        chapter_count=len(nodes),
        total_word_count=sum(node.word_count for node in nodes),
    )


# ---------------------------------------------------------------- 改名与移动（W1）


def rename_project(
    session: Session, *, project_id: uuid.UUID, title: str | None = None, description: str | None = None
) -> Project:
    project = get_project(session, project_id)
    if title is not None:
        if not title.strip():
            raise ApiError(422, "TITLE_EMPTY", "作品标题不能为空")
        project.title = title
    if description is not None:
        project.description = description
    session.commit()
    session.refresh(project)
    return project


def rename_volume(session: Session, *, volume_id: uuid.UUID, title: str) -> Volume:
    volume = session.scalars(select(Volume).where(Volume.id == volume_id)).first()
    if volume is None:
        raise not_found("卷", volume_id)
    if not title.strip():
        raise ApiError(422, "TITLE_EMPTY", "卷标题不能为空")
    volume.title = title
    session.commit()
    session.refresh(volume)
    return volume


def rename_chapter(session: Session, *, chapter_id: uuid.UUID, title: str) -> Chapter:
    chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
    if chapter is None:
        raise not_found("章节", chapter_id)
    if not title.strip():
        raise ApiError(422, "TITLE_EMPTY", "章节标题不能为空")
    chapter.title = title
    session.commit()
    session.refresh(chapter)
    return chapter


def move_chapter(
    session: Session,
    *,
    chapter_id: uuid.UUID,
    target_volume_id: uuid.UUID,
    target_index: int,
) -> ChapterNode:
    """把一章移到目标卷的第 `target_index` 位（1 起；越界自动夹到末尾）。

    卷内排序与跨卷拖放共用这一条路径：先把两个受影响卷的 `order_index`
    重排成 1..n（两阶段写负数绕开 `uq_chapters_volume_order`），
    再整体重编 `global_index`，保证目录树与全书序号始终一致。
    """
    chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
    if chapter is None:
        raise not_found("章节", chapter_id)
    project = _lock_project(session, chapter.project_id)

    volume = session.scalars(
        select(Volume).where(Volume.id == target_volume_id, Volume.project_id == project.id)
    ).first()
    if volume is None:
        raise volume_not_found(target_volume_id, project.id)

    source_volume_id = chapter.volume_id
    target_chapters = [
        item
        for item in session.scalars(
            select(Chapter).where(Chapter.volume_id == volume.id).order_by(Chapter.order_index)
        ).all()
        if item.id != chapter.id
    ]
    position = max(0, min(target_index - 1, len(target_chapters)))
    target_chapters.insert(position, chapter)

    chapter.volume_id = volume.id
    _renumber_volume_chapters(session, volume.id, target_chapters)
    if source_volume_id != volume.id:
        remaining = list(
            session.scalars(
                select(Chapter).where(Chapter.volume_id == source_volume_id).order_by(Chapter.order_index)
            ).all()
        )
        _renumber_volume_chapters(session, source_volume_id, remaining)
    _renumber_global_index(session, project.id)

    session.commit()
    session.refresh(chapter)
    return ChapterNode(chapter=chapter, current=None)


def _renumber_volume_chapters(session: Session, volume_id: uuid.UUID, ordered: list[Chapter]) -> None:
    """把某一卷的章按给定顺序重编为 1..n（两阶段，避免卷内唯一约束瞬时冲突）。"""
    for item in ordered:
        if item.order_index > 0:
            item.order_index = -item.order_index
    session.flush()
    for index, item in enumerate(ordered, start=1):
        item.order_index = index
    session.flush()
    _ = volume_id  # 仅用于可读性：调用方保证 ordered 都属于这一卷


__all__ = [
    "DEFAULT_VOLUME_TITLE",
    "ChapterNode",
    "ProjectTreeData",
    "create_chapter",
    "create_project",
    "create_volume",
    "get_chapter_node",
    "get_project",
    "list_chapter_nodes",
    "list_projects",
    "list_volumes",
    "move_chapter",
    "project_tree",
    "rename_chapter",
    "rename_project",
    "rename_volume",
]
