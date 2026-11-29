"""本体管理：实体类与关系类型的增改查，版本单调递增并投影到图库。"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.deps import Principal
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.domain.enums import AuditAction, OntologyStatus
from app.infra.db.models import (
    OntologyAttributeGroup,
    OntologyClass,
    OntologyRelation,
)
from app.infra.db.repositories import OntologyRepository
from app.infra.graph.ontology_projection import (
    project_class_safe,
    project_workspace,
    unproject_class_safe,
)
from app.schemas.ontology import (
    MAX_ATTRIBUTES,
    OntologyAttributeGroupCreateRequest,
    OntologyAttributeGroupItem,
    OntologyAttributeGroupListResponse,
    OntologyAttributeGroupRef,
    OntologyAttributeGroupUpdateRequest,
    OntologyClassCreateRequest,
    OntologyClassItem,
    OntologyClassListResponse,
    OntologyClassUpdateRequest,
    OntologyRelationCreateRequest,
    OntologyRelationItem,
    OntologyRelationListResponse,
    OntologyRelationUpdateRequest,
    normalize_attributes,
)
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)

GroupAttributes = tuple[str, dict[str, Any]]


def _merge_attributes(
    class_attributes: dict[str, Any],
    groups: list[GroupAttributes] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """合并组属性与本地属性，返回有效属性和冲突列表。

    ``groups`` 是 ``(组编码, 属性定义)``，调用方负责排序。冲突时本地属性优先，
    这样读取历史脏数据不会让列表接口失败；写入路径会检查冲突并拒绝。
    """
    effective: dict[str, Any] = {}
    source: dict[str, str] = {}
    conflicts: list[dict[str, Any]] = []

    for group_code, raw_attributes in groups or []:
        normalized = normalize_attributes(raw_attributes or {}, lenient=True)
        for code, definition in normalized.items():
            if code in effective:
                conflicts.append(
                    {
                        "attribute": code,
                        "reason": "group_conflict",
                        "sources": [source[code], group_code],
                    }
                )
                continue
            effective[code] = definition
            source[code] = group_code

    local = normalize_attributes(class_attributes or {}, lenient=True)
    for code, definition in local.items():
        if code in effective:
            conflicts.append(
                {
                    "attribute": code,
                    "reason": "class_conflict",
                    "group": source[code],
                }
            )
        # 宽松读取时本地属性优先；严格写入会在下面抛错。
        effective[code] = definition
        source[code] = "class"

    return effective, conflicts


def merge_attributes(
    class_attributes: dict[str, Any],
    groups: list[GroupAttributes] | None = None,
    *,
    strict: bool = True,
    class_code: str | None = None,
) -> dict[str, Any]:
    effective, conflicts = _merge_attributes(class_attributes, groups)
    if strict and conflicts:
        first = conflicts[0]
        raise ConflictError(
            f"属性编码冲突：{first['attribute']}",
            data={**first, "class_code": class_code},
        )
    if conflicts:
        logger.warning("实体类 %s 的有效属性存在编码冲突，读取时本地属性优先", class_code)
    return effective


def _ensure_effective_size(
    effective: dict[str, Any],
    *,
    class_code: str | None = None,
    conflict: bool = False,
) -> None:
    if len(effective) <= MAX_ATTRIBUTES:
        return
    message = f"合并公共属性后属性定义不得超过 {MAX_ATTRIBUTES} 个"
    data = {"class_code": class_code, "attribute_count": len(effective)}
    if conflict:
        raise ConflictError(message, data=data)
    raise BadRequestError(message, data=data)


def _group_payload(groups: list[OntologyAttributeGroup]) -> list[GroupAttributes]:
    return [(group.code, group.attributes or {}) for group in groups]


def attribute_group_ref(row: OntologyAttributeGroup) -> OntologyAttributeGroupRef:
    return OntologyAttributeGroupRef(
        id=str(row.id),
        code=row.code,
        name=row.name,
        status=row.status,
        version=row.version,
        attributes=row.attributes or {},
    )


def attribute_group_item(
    row: OntologyAttributeGroup, *, class_count: int = 0
) -> OntologyAttributeGroupItem:
    return OntologyAttributeGroupItem(
        id=str(row.id),
        code=row.code,
        name=row.name,
        description=row.description,
        attributes=row.attributes or {},
        version=row.version,
        status=row.status,
        class_count=class_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def class_item(
    row: OntologyClass, groups: list[OntologyAttributeGroup] | None = None
) -> OntologyClassItem:
    group_rows = groups or []
    effective = merge_attributes(
        row.attributes or {},
        _group_payload(group_rows),
        strict=False,
        class_code=row.code,
    )
    return OntologyClassItem(
        id=str(row.id),
        code=row.code,
        name=row.name,
        description=row.description,
        parent_id=str(row.parent_id) if row.parent_id else None,
        attributes=row.attributes or {},
        identity_keys=list(row.identity_keys or []),
        attribute_groups=[attribute_group_ref(group) for group in group_rows],
        effective_attributes=effective,
        version=row.version,
        status=row.status,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def relation_item(
    row: OntologyRelation,
    source_code: str,
    target_code: str,
) -> OntologyRelationItem:
    return OntologyRelationItem(
        id=str(row.id),
        code=row.code,
        name=row.name,
        description=row.description,
        source_class_id=str(row.source_class_id),
        target_class_id=str(row.target_class_id),
        source_class_code=source_code,
        target_class_code=target_code,
        attributes=row.attributes or {},
        version=row.version,
        status=row.status,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _ensure_identity_keys(
    attributes: dict[str, Any],
    identity_keys: list[str],
    *,
    removing_attributes: bool,
    conflict: bool = False,
    class_code: str | None = None,
) -> None:
    """标识键必须引用本类已定义的属性。

    ``removing_attributes`` 为真时说明本次更新只改了属性集合（没提交标识键），
    此时缺失的引用就是"删掉了仍被引用的属性"，错误信息要直接指向修复方式。
    """
    missing = [code for code in identity_keys if code not in attributes]
    if not missing:
        return
    data = {"identity_keys": missing, "class_code": class_code}
    if conflict:
        raise ConflictError(
            f"解除公共属性组后标识键将失效：{', '.join(missing)}",
            data=data,
        )
    if removing_attributes:
        raise BadRequestError(
            f"属性 {', '.join(missing)} 仍被标识键引用，请先移除标识键再删除该属性",
            data={"identity_keys": missing},
        )
    raise BadRequestError(
        f"标识键引用了未定义的属性：{', '.join(missing)}",
        data={"identity_keys": missing},
    )


class OntologyService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = OntologyRepository(db)
        self.audit = AuditService(db)

    # ---- 查询 ----
    def list_classes(
        self, principal: Principal, *, include_disabled: bool = False
    ) -> OntologyClassListResponse:
        rows = self.repo.list_classes(
            principal.user.workspace_id, include_disabled=include_disabled
        )
        group_map = self.repo.list_class_group_map(
            principal.user.workspace_id, include_disabled=True
        )
        return OntologyClassListResponse(
            items=[class_item(row, group_map.get(row.id, [])) for row in rows],
            total=len(rows),
            version=self.repo.current_version(principal.user.workspace_id),
        )

    def list_attribute_groups(
        self, principal: Principal, *, include_disabled: bool = False
    ) -> OntologyAttributeGroupListResponse:
        rows = self.repo.list_attribute_groups(
            principal.user.workspace_id, include_disabled=include_disabled
        )
        return OntologyAttributeGroupListResponse(
            items=[
                attribute_group_item(
                    row, class_count=self.repo.count_group_classes(row.id)
                )
                for row in rows
            ],
            total=len(rows),
            version=self.repo.current_version(principal.user.workspace_id),
        )

    def list_relations(
        self, principal: Principal, *, include_disabled: bool = False
    ) -> OntologyRelationListResponse:
        relations = self.repo.list_relations(
            principal.user.workspace_id, include_disabled=include_disabled
        )
        codes = {
            row.id: row.code
            for row in self.repo.list_classes(
                principal.user.workspace_id, include_disabled=True
            )
        }
        return OntologyRelationListResponse(
            items=[
                relation_item(
                    row,
                    codes.get(row.source_class_id, ""),
                    codes.get(row.target_class_id, ""),
                )
                for row in relations
            ],
            total=len(relations),
            version=self.repo.current_version(principal.user.workspace_id),
        )

    # ---- 公共属性组 ----
    def create_attribute_group(
        self,
        principal: Principal,
        payload: OntologyAttributeGroupCreateRequest,
        *,
        ip: str | None = None,
    ) -> OntologyAttributeGroupItem:
        if self.repo.attribute_group_by_code(
            principal.user.workspace_id, payload.code
        ):
            raise ConflictError("公共属性组编码已存在", data={"code": payload.code})

        row = OntologyAttributeGroup(
            workspace_id=principal.user.workspace_id,
            code=payload.code,
            name=payload.name,
            description=payload.description,
            attributes=payload.attributes_payload(),
            version=self.repo.current_version(principal.user.workspace_id) + 1,
            status=payload.status,
            created_by=principal.user_id,
        )
        self.repo.add_attribute_group(row)
        self.audit.record(
            AuditAction.ONTOLOGY_ATTRIBUTE_GROUP_CREATE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=principal.user.workspace_id,
            object_type="ontology_attribute_group",
            object_id=row.id,
            after={
                "code": row.code,
                "name": row.name,
                "version": row.version,
                "status": row.status,
            },
            ip=ip,
        )
        self.db.commit()
        return attribute_group_item(row)

    def update_attribute_group(
        self,
        principal: Principal,
        group_id: uuid.UUID,
        payload: OntologyAttributeGroupUpdateRequest,
        *,
        ip: str | None = None,
    ) -> OntologyAttributeGroupItem:
        row = self._attribute_group(principal, group_id)
        affected = self.repo.list_classes_for_group(row.id)
        affected_codes = [item.code for item in affected]
        before = {
            "code": row.code,
            "name": row.name,
            "version": row.version,
            "status": row.status,
            "affected_classes": affected_codes,
        }

        if payload.status == OntologyStatus.INVALID.value and affected:
            raise ConflictError(
                f"公共属性组仍被 {len(affected)} 个实体类引用，请先解除引用再停用",
                data={"classes": affected_codes},
            )

        attributes = payload.attributes_payload()
        if attributes is not None and affected:
            violations: list[dict[str, Any]] = []
            for class_row in affected:
                other_groups = [
                    group
                    for group in self.repo.list_class_groups(class_row.id)
                    if group.id != row.id
                ]
                effective, conflicts = _merge_attributes(
                    class_row.attributes or {},
                    _group_payload(other_groups) + [(row.code, attributes)],
                )
                if conflicts:
                    first = conflicts[0]
                    violations.append(
                        {
                            "class_code": class_row.code,
                            "reason": "attribute_conflict",
                            "attribute": first["attribute"],
                        }
                    )
                    continue
                if len(effective) > MAX_ATTRIBUTES:
                    violations.append(
                        {
                            "class_code": class_row.code,
                            "reason": "too_many_attributes",
                            "attribute_count": len(effective),
                        }
                    )
                    continue
                missing = [
                    code
                    for code in (class_row.identity_keys or [])
                    if code not in effective
                ]
                if missing:
                    violations.append(
                        {
                            "class_code": class_row.code,
                            "reason": "identity_key_missing",
                            "attribute": missing[0],
                            "identity_keys": missing,
                        }
                    )
            if violations:
                raise ConflictError(
                    f"公共属性组更新会导致 {len(violations)} 个实体类冲突",
                    data={"classes": violations},
                )

        if payload.status is not None:
            row.status = payload.status
        if payload.name is not None:
            row.name = payload.name
        if payload.description is not None:
            row.description = payload.description
        if attributes is not None:
            row.attributes = attributes

        row.version = self.repo.current_version(principal.user.workspace_id) + 1
        self.audit.record(
            AuditAction.ONTOLOGY_ATTRIBUTE_GROUP_UPDATE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=principal.user.workspace_id,
            object_type="ontology_attribute_group",
            object_id=row.id,
            before=before,
            after={
                "code": row.code,
                "name": row.name,
                "version": row.version,
                "status": row.status,
                "affected_classes": affected_codes,
            },
            ip=ip,
        )
        self.db.commit()
        return attribute_group_item(row, class_count=len(affected))

    def delete_attribute_group(
        self,
        principal: Principal,
        group_id: uuid.UUID,
        *,
        ip: str | None = None,
    ) -> None:
        row = self._attribute_group(principal, group_id)
        affected = self.repo.list_classes_for_group(row.id)
        if affected:
            raise ConflictError(
                f"公共属性组仍被 {len(affected)} 个实体类引用，请先解除引用",
                data={"classes": [item.code for item in affected]},
            )

        self.audit.record(
            AuditAction.ONTOLOGY_ATTRIBUTE_GROUP_DELETE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=row.workspace_id,
            object_type="ontology_attribute_group",
            object_id=row.id,
            before={
                "code": row.code,
                "name": row.name,
                "version": row.version,
                "status": row.status,
            },
            ip=ip,
        )
        self.repo.delete_attribute_group(row)
        self.db.commit()

    # ---- 实体类 ----
    def create_class(
        self,
        principal: Principal,
        payload: OntologyClassCreateRequest,
        *,
        ip: str | None = None,
    ) -> OntologyClassItem:
        if self.repo.class_by_code(principal.user.workspace_id, payload.code):
            raise ConflictError("实体类编码已存在", data={"code": payload.code})
        parent = self._parent(principal, payload.parent_id)

        attributes = payload.attributes_payload()
        identity_keys = list(payload.identity_keys)
        groups = self._resolve_groups(principal, payload.attribute_group_ids)
        effective = merge_attributes(
            attributes,
            _group_payload(groups),
            strict=True,
            class_code=payload.code,
        )
        _ensure_effective_size(effective, class_code=payload.code)
        _ensure_identity_keys(
            effective,
            identity_keys,
            removing_attributes=False,
            class_code=payload.code,
        )

        row = OntologyClass(
            workspace_id=principal.user.workspace_id,
            code=payload.code,
            name=payload.name,
            description=payload.description,
            parent_id=parent.id if parent else None,
            attributes=attributes,
            identity_keys=identity_keys,
            version=self.repo.current_version(principal.user.workspace_id) + 1,
            status=payload.status,
            created_by=principal.user_id,
        )
        self.repo.add_class(row)
        self.db.flush()
        self.repo.replace_class_groups(row.id, [group.id for group in groups])
        self.audit.record(
            AuditAction.ONTOLOGY_CLASS_CREATE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=principal.user.workspace_id,
            object_type="ontology_class",
            object_id=row.id,
            after={
                "code": row.code,
                "name": row.name,
                "version": row.version,
                "status": row.status,
                "attribute_groups": [group.code for group in groups],
                "effective_attribute_count": len(effective),
            },
            ip=ip,
        )
        self.db.commit()
        project_class_safe(row, parent.code if parent else None)
        return class_item(row, groups)

    def update_class(
        self,
        principal: Principal,
        class_id: uuid.UUID,
        payload: OntologyClassUpdateRequest,
        *,
        ip: str | None = None,
    ) -> OntologyClassItem:
        row = self._class(principal, class_id)
        before = {"name": row.name, "version": row.version, "status": row.status}

        attributes = payload.attributes_payload()
        local_attributes = (
            attributes
            if attributes is not None
            else normalize_attributes(row.attributes, lenient=True)
        )
        current_groups = self.repo.list_class_groups(row.id)
        before["attribute_groups"] = [group.code for group in current_groups]
        if payload.attribute_group_ids is not None:
            groups = self._resolve_groups(principal, payload.attribute_group_ids)
            removed_group_ids = {group.id for group in current_groups} - {
                group.id for group in groups
            }
        else:
            groups = current_groups
            removed_group_ids = set()

        identity_keys = (
            list(payload.identity_keys)
            if payload.identity_keys is not None
            else list(row.identity_keys or [])
        )
        effective = merge_attributes(
            local_attributes,
            _group_payload(groups),
            strict=True,
            class_code=row.code,
        )
        _ensure_effective_size(effective, class_code=row.code)
        _ensure_identity_keys(
            effective,
            identity_keys,
            removing_attributes=attributes is not None and payload.identity_keys is None,
            conflict=bool(removed_group_ids),
            class_code=row.code,
        )

        if payload.status is not None:
            row.status = payload.status
        if payload.name is not None:
            row.name = payload.name
        if payload.description is not None:
            row.description = payload.description
        if attributes is not None:
            row.attributes = attributes
        if payload.identity_keys is not None:
            row.identity_keys = identity_keys
        if payload.attribute_group_ids is not None:
            self.repo.replace_class_groups(
                row.id, [group.id for group in groups]
            )
        if "parent_id" in payload.model_fields_set:
            parent = self._parent(principal, payload.parent_id)
            if parent is not None:
                self._ensure_no_cycle(principal, row, parent)
            row.parent_id = parent.id if parent else None

        row.version = self.repo.current_version(principal.user.workspace_id) + 1
        self.audit.record(
            AuditAction.ONTOLOGY_CLASS_UPDATE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=principal.user.workspace_id,
            object_type="ontology_class",
            object_id=row.id,
            before=before,
            after={
                "name": row.name,
                "version": row.version,
                "status": row.status,
                "attribute_groups": [group.code for group in groups],
                "effective_attribute_count": len(effective),
            },
            ip=ip,
        )
        self.db.commit()

        parent_code = None
        if row.parent_id:
            parent_row = self.repo.get_class(row.parent_id)
            parent_code = parent_row.code if parent_row else None
        project_class_safe(row, parent_code)
        return class_item(row, groups)

    def delete_class(
        self,
        principal: Principal,
        class_id: uuid.UUID,
        *,
        ip: str | None = None,
    ) -> None:
        """物理删除实体类：被关系类型引用时拒绝，子类升为根类，图库节点同步摘除。"""
        row = self._class(principal, class_id)
        references = self.repo.count_class_relations(row.id)
        if references:
            raise ConflictError(
                f"该实体类被 {references} 个关系类型引用，请先删除这些关系类型",
                data={"relations": references},
            )

        snapshot = {
            "code": row.code,
            "name": row.name,
            "version": row.version,
            "status": row.status,
            "parent_id": str(row.parent_id) if row.parent_id else None,
        }
        workspace_id = row.workspace_id
        code = row.code

        self.repo.detach_children(row.id)
        self.audit.record(
            AuditAction.ONTOLOGY_CLASS_DELETE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=workspace_id,
            object_type="ontology_class",
            object_id=row.id,
            before=snapshot,
            ip=ip,
        )
        self.repo.delete_class(row)
        self.db.commit()
        unproject_class_safe(workspace_id, code)

    # ---- 关系类型 ----
    def create_relation(
        self,
        principal: Principal,
        payload: OntologyRelationCreateRequest,
        *,
        ip: str | None = None,
    ) -> OntologyRelationItem:
        if self.repo.relation_by_code(principal.user.workspace_id, payload.code):
            raise ConflictError("关系类型编码已存在", data={"code": payload.code})
        source = self._class(principal, payload.source_class_id)
        target = self._class(principal, payload.target_class_id)

        row = OntologyRelation(
            workspace_id=principal.user.workspace_id,
            code=payload.code,
            name=payload.name,
            description=payload.description,
            source_class_id=source.id,
            target_class_id=target.id,
            attributes=payload.attributes_payload(),
            version=self.repo.current_version(principal.user.workspace_id) + 1,
            status=payload.status,
            created_by=principal.user_id,
        )
        self.repo.add_relation(row)
        self.audit.record(
            AuditAction.ONTOLOGY_RELATION_CREATE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=principal.user.workspace_id,
            object_type="ontology_relation",
            object_id=row.id,
            after={
                "code": row.code,
                "source": source.code,
                "target": target.code,
                "version": row.version,
                "status": row.status,
            },
            ip=ip,
        )
        self.db.commit()
        return relation_item(row, source.code, target.code)

    def update_relation(
        self,
        principal: Principal,
        relation_id: uuid.UUID,
        payload: OntologyRelationUpdateRequest,
        *,
        ip: str | None = None,
    ) -> OntologyRelationItem:
        row = self._relation(principal, relation_id)
        before = {"name": row.name, "version": row.version, "status": row.status}

        if payload.status is not None:
            row.status = payload.status
        if payload.name is not None:
            row.name = payload.name
        if payload.description is not None:
            row.description = payload.description
        if payload.attributes is not None:
            row.attributes = payload.attributes_payload()
        if payload.source_class_id is not None:
            row.source_class_id = self._class(principal, payload.source_class_id).id
        if payload.target_class_id is not None:
            row.target_class_id = self._class(principal, payload.target_class_id).id

        row.version = self.repo.current_version(principal.user.workspace_id) + 1
        source = self.repo.get_class(row.source_class_id)
        target = self.repo.get_class(row.target_class_id)
        self.audit.record(
            AuditAction.ONTOLOGY_RELATION_UPDATE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=principal.user.workspace_id,
            object_type="ontology_relation",
            object_id=row.id,
            before=before,
            after={"name": row.name, "version": row.version, "status": row.status},
            ip=ip,
        )
        self.db.commit()
        return relation_item(
            row,
            source.code if source else "",
            target.code if target else "",
        )

    def delete_relation(
        self,
        principal: Principal,
        relation_id: uuid.UUID,
        *,
        ip: str | None = None,
    ) -> None:
        row = self._relation(principal, relation_id)
        source = self.repo.get_class(row.source_class_id) if row.source_class_id else None
        target = self.repo.get_class(row.target_class_id) if row.target_class_id else None
        self.audit.record(
            AuditAction.ONTOLOGY_RELATION_DELETE,
            actor_id=principal.user_id,
            actor_name=principal.user.username,
            workspace_id=row.workspace_id,
            object_type="ontology_relation",
            object_id=row.id,
            before={
                "code": row.code,
                "name": row.name,
                "source": source.code if source else None,
                "target": target.code if target else None,
                "version": row.version,
                "status": row.status,
            },
            ip=ip,
        )
        self.repo.delete_relation(row)
        self.db.commit()

    def resync(self, principal: Principal) -> int:
        """整体重放本体到图库，用于图库恢复后补齐 :Class 节点。"""
        rows = self.repo.list_classes(principal.user.workspace_id, include_disabled=True)
        return project_workspace(rows)

    # ---- 内部 ----
    def _class(self, principal: Principal, class_id: uuid.UUID) -> OntologyClass:
        row = self.repo.get_class(class_id)
        if row is None or row.workspace_id != principal.user.workspace_id:
            raise NotFoundError("实体类不存在")
        return row

    def _attribute_group(
        self, principal: Principal, group_id: uuid.UUID
    ) -> OntologyAttributeGroup:
        row = self.repo.get_attribute_group(group_id)
        if row is None or row.workspace_id != principal.user.workspace_id:
            raise NotFoundError("公共属性组不存在")
        return row

    def _resolve_groups(
        self, principal: Principal, group_ids: list[uuid.UUID]
    ) -> list[OntologyAttributeGroup]:
        groups = [self._attribute_group(principal, group_id) for group_id in group_ids]
        disabled = [group.code for group in groups if group.status != OntologyStatus.VALID.value]
        if disabled:
            raise BadRequestError(
                f"公共属性组已停用：{', '.join(disabled)}",
                data={"groups": disabled},
            )
        return sorted(groups, key=lambda group: group.code)

    def _relation(self, principal: Principal, relation_id: uuid.UUID) -> OntologyRelation:
        row = self.repo.get_relation(relation_id)
        if row is None or row.workspace_id != principal.user.workspace_id:
            raise NotFoundError("关系类型不存在")
        return row

    def _parent(self, principal: Principal, parent_id: uuid.UUID | None) -> OntologyClass | None:
        if parent_id is None:
            return None
        return self._class(principal, parent_id)

    def _ensure_no_cycle(
        self, principal: Principal, row: OntologyClass, parent: OntologyClass
    ) -> None:
        """沿父链上溯，遇到自己说明把子孙挂成了自己的父节点。"""
        seen: set[uuid.UUID] = set()
        current: OntologyClass | None = parent
        while current is not None:
            if current.id == row.id:
                raise BadRequestError(
                    "父类不能是自身或自身的子孙", data={"parent_id": str(parent.id)}
                )
            if current.id in seen or current.parent_id is None:
                break
            seen.add(current.id)
            current = self.repo.get_class(current.parent_id)


def ontology_schema_snapshot(
    db: Session, workspace_id: uuid.UUID
) -> tuple[dict[str, OntologyClass], dict[str, OntologyRelation]]:
    """抽取时冻结的本体快照：code -> 定义。"""
    repo = OntologyRepository(db)
    classes = {row.code: row for row in repo.list_classes(workspace_id)}
    relations = {
        row.code: row
        for row in repo.list_relations(workspace_id)
        if row.source_class_id and row.target_class_id
    }
    return classes, relations


def attribute_group_snapshot(
    db: Session, workspace_id: uuid.UUID
) -> dict[uuid.UUID, list[OntologyAttributeGroup]]:
    """抽取时冻结的公共属性组映射：class_id -> 启用组。"""
    return OntologyRepository(db).list_class_group_map(workspace_id)
