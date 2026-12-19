"""Project-scoped documents authored separately from chapter text and extracted memory."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import not_found, stale_revision
from wenmo.storage.models.writing import PlanningDocument, PlanningHistory
from wenmo.writing.chapters import validate_formats
from wenmo.writing.structure import get_project


def list_documents(session: Session, project_id: UUID) -> list[PlanningDocument]:
    get_project(session, project_id)
    return list(
        session.scalars(
            select(PlanningDocument)
            .where(PlanningDocument.project_id == project_id)
            .order_by(PlanningDocument.created_at, PlanningDocument.id)
        )
    )


def get_document(session: Session, project_id: UUID, document_id: UUID, *, lock: bool = False) -> PlanningDocument:
    query = select(PlanningDocument).where(
        PlanningDocument.project_id == project_id,
        PlanningDocument.id == document_id,
    )
    document = session.scalars(query.with_for_update() if lock else query).one_or_none()
    if document is None:
        raise not_found("创作文档", document_id)
    return document


def create_document(session: Session, project_id: UUID, kind: str, title: str) -> PlanningDocument:
    get_project(session, project_id)
    document = PlanningDocument(project_id=project_id, kind=kind, title=title)
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


def save_document(
    session: Session,
    project_id: UUID,
    document_id: UUID,
    *,
    title: str,
    content: str,
    formats: list[dict] | None,
    expected_version: int,
) -> PlanningDocument:
    document = get_document(session, project_id, document_id, lock=True)
    if document.version != expected_version:
        raise stale_revision(expected=expected_version, current=document.version)
    validate_formats(content, formats)
    session.add(PlanningHistory(document_id=document.id, version=document.version, title=document.title,
                                content=document.content, formats=document.formats))
    document.title = title
    document.content = content
    document.formats = formats or None
    document.version += 1
    session.commit()
    session.refresh(document)
    return document
