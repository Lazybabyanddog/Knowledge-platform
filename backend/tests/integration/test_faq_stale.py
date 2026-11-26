import uuid

from app.core.config import settings
from app.infra.db.models import AppUser, Document, DocumentVersion
from app.infra.db.models.faq import FaqEntry, FaqSourceDocument
from app.services.index_service import reset_version_index


def test_document_version_change_marks_faq_stale_without_offline(db) -> None:  # noqa: ANN001
    admin = db.query(AppUser).filter(AppUser.username == settings.seed_admin_username).one()
    document = Document(
        workspace_id=admin.workspace_id,
        title=f"FAQ 来源测试 {uuid.uuid4().hex[:8]}",
        doc_type="txt",
        status="published",
        sensitivity="public",
    )
    db.add(document)
    db.flush()

    version = DocumentVersion(
        document_id=document.id,
        version_no=1,
        storage_key=f"faq-test/{uuid.uuid4().hex}",
        file_name="faq-test.txt",
        file_size=1,
        mime_type="text/plain",
        checksum=uuid.uuid4().hex,
    )
    db.add(version)

    entry = FaqEntry(
        workspace_id=admin.workspace_id,
        sensitivity="public",
        question="测试问题？",
        answer="测试答案",
        status="published",
    )
    db.add(entry)
    db.flush()
    db.add(FaqSourceDocument(faq_id=entry.id, document_id=document.id))
    db.commit()

    reset_version_index(db, version)
    db.commit()

    db.refresh(entry)
    assert entry.stale_reason == "来源文档索引已重建"
    assert entry.status == "published"

    db.query(FaqSourceDocument).filter(FaqSourceDocument.faq_id == entry.id).delete()
    db.delete(entry)
    db.delete(document)
    db.commit()
