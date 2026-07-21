"""Validation and use-case service for shared categories and tags."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from app.database.repositories.taxonomy_repository import TaxonomyRepository
from app.models.taxonomy import Category, Tag, TaxonomyUsage
from app.utils.logger import get_logger

logger = get_logger("services.taxonomy_service")


class TaxonomyError(Exception):
    pass


class TaxonomyValidationError(TaxonomyError):
    pass


class TaxonomyNotFoundError(TaxonomyError):
    pass


def _system_now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _normalize_name(value, label: str) -> str:
    cleaned = str(value).strip() if value is not None else ""
    if not cleaned:
        raise TaxonomyValidationError(f"{label}名称不能为空。")
    if len(cleaned) > 80:
        raise TaxonomyValidationError(f"{label}名称不能超过 80 个字符。")
    return cleaned


class TaxonomyService:
    def __init__(
        self,
        repository: TaxonomyRepository,
        clock: Callable[[], datetime] | None = None,
    ):
        self._repo = repository
        self._clock = clock or _system_now

    def _now(self) -> datetime:
        return self._clock().replace(microsecond=0)

    # ---------- categories ----------

    def list_categories(self) -> list[Category]:
        return self._repo.list_categories()

    def create_category(self, name) -> Category:
        cleaned = _normalize_name(name, "分类")
        if self._repo.find_category_by_name(cleaned) is not None:
            raise TaxonomyValidationError("分类名称已存在。")
        category = self._repo.insert_category(cleaned, self._now())
        logger.info("创建分类 #%s: %s", category.id, category.name)
        return category

    def rename_category(self, category_id: int, name) -> Category:
        category_id = self._positive_id(category_id, "分类")
        current = self._repo.get_category(category_id)
        if current is None:
            raise TaxonomyNotFoundError("分类不存在，可能已被删除。")
        cleaned = _normalize_name(name, "分类")
        duplicate = self._repo.find_category_by_name(cleaned)
        if duplicate is not None and duplicate.id != category_id:
            raise TaxonomyValidationError("分类名称已存在。")
        self._repo.update_category(category_id, cleaned, self._now())
        result = self._repo.get_category(category_id)
        logger.info("重命名分类 #%s: %s", category_id, cleaned)
        return result

    def delete_category(self, category_id: int) -> TaxonomyUsage:
        category_id = self._positive_id(category_id, "分类")
        if self._repo.get_category(category_id) is None:
            raise TaxonomyNotFoundError("分类不存在，可能已被删除。")
        usage = self._repo.category_usage(category_id)
        self._repo.delete_category(category_id)
        logger.info(
            "删除分类 #%s；%s 个对象回到未分类", category_id, usage.total_count
        )
        return usage

    def category_usage(self, category_id: int) -> TaxonomyUsage:
        category_id = self._positive_id(category_id, "分类")
        if self._repo.get_category(category_id) is None:
            raise TaxonomyNotFoundError("分类不存在，可能已被删除。")
        return self._repo.category_usage(category_id)

    # ---------- tags ----------

    def list_tags(self) -> list[Tag]:
        return self._repo.list_tags()

    def create_tag(self, name) -> Tag:
        cleaned = _normalize_name(name, "标签")
        if self._repo.find_tag_by_name(cleaned) is not None:
            raise TaxonomyValidationError("标签名称已存在。")
        tag = self._repo.insert_tag(cleaned, self._now())
        logger.info("创建标签 #%s: %s", tag.id, tag.name)
        return tag

    def rename_tag(self, tag_id: int, name) -> Tag:
        tag_id = self._positive_id(tag_id, "标签")
        current = self._repo.get_tag(tag_id)
        if current is None:
            raise TaxonomyNotFoundError("标签不存在，可能已被删除。")
        cleaned = _normalize_name(name, "标签")
        duplicate = self._repo.find_tag_by_name(cleaned)
        if duplicate is not None and duplicate.id != tag_id:
            raise TaxonomyValidationError("标签名称已存在。")
        self._repo.update_tag(tag_id, cleaned, self._now())
        result = self._repo.get_tag(tag_id)
        logger.info("重命名标签 #%s: %s", tag_id, cleaned)
        return result

    def delete_tag(self, tag_id: int) -> TaxonomyUsage:
        tag_id = self._positive_id(tag_id, "标签")
        if self._repo.get_tag(tag_id) is None:
            raise TaxonomyNotFoundError("标签不存在，可能已被删除。")
        usage = self._repo.tag_usage(tag_id)
        self._repo.delete_tag(tag_id)
        logger.info("删除标签 #%s；解除 %s 个关联", tag_id, usage.total_count)
        return usage

    def tag_usage(self, tag_id: int) -> TaxonomyUsage:
        tag_id = self._positive_id(tag_id, "标签")
        if self._repo.get_tag(tag_id) is None:
            raise TaxonomyNotFoundError("标签不存在，可能已被删除。")
        return self._repo.tag_usage(tag_id)

    # ---------- assignment validation / hydration ----------

    @staticmethod
    def _positive_id(value, label: str) -> int:
        if isinstance(value, bool):
            raise TaxonomyValidationError(f"{label} ID 必须是正整数。")
        try:
            result = int(value)
        except (TypeError, ValueError):
            raise TaxonomyValidationError(
                f"{label} ID 必须是正整数。"
            ) from None
        if result <= 0:
            raise TaxonomyValidationError(f"{label} ID 必须是正整数。")
        return result

    def normalize_category_id(self, value) -> int | None:
        if value is None or value == "" or value == 0 or value == "0":
            return None
        category_id = self._positive_id(value, "分类")
        if self._repo.get_category(category_id) is None:
            raise TaxonomyValidationError("所选分类不存在，可能已被删除。")
        return category_id

    def normalize_tag_ids(self, values) -> tuple[int, ...]:
        result: list[int] = []
        seen: set[int] = set()
        for value in values or ():
            tag_id = self._positive_id(value, "标签")
            if tag_id not in seen:
                seen.add(tag_id)
                result.append(tag_id)
        if result:
            existing = {tag.id for tag in self._repo.list_tags()}
            if set(result) - existing:
                raise TaxonomyValidationError("所选标签不存在，可能已被删除。")
        return tuple(result)

    def category_map(
        self, scope: str, entity_ids
    ) -> dict[int, Category | None]:
        return self._repo.category_map(scope, entity_ids)

    def tag_map(self, scope: str, entity_ids) -> dict[int, list[Tag]]:
        return self._repo.tag_map(scope, entity_ids)

    def tag_ids_for(self, scope: str, entity_id: int) -> list[int]:
        return self._repo.tag_ids_for(scope, entity_id)
