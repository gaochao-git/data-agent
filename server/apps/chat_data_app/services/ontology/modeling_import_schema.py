"""Physical-source-first 本体建模导入文件契约。

文件保存数据源组、物理表、物理列和本体 API 名，不保存成员或连接信息。
平台按文件中的数据源组解析真实表与 View，并完成物理来源绑定。
解析阶段严格拒绝未知字段、重复 YAML 键和结构冲突。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

FORMAT_NAME = "chatdata.ontology-modeling"
SCHEMA_VERSION = 1
MAX_DOCUMENT_CHARS = 2_000_000
MAX_OBJECTS = 200
MAX_PROPERTIES_PER_OBJECT = 500
MAX_RELATIONS = 500
API_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,128}$")
ONTOLOGY_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,64}$")


class ModelingImportError(ValueError):
    """建模文件语法或契约校验失败。"""


class StrictModel(BaseModel):
    """导入契约基础模型：禁止未知字段和隐式字段名漂移。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ImportOntology(StrictModel):
    """本体容器元数据。"""

    ontology_name: str
    display_name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=512)

    @field_validator("ontology_name")
    @classmethod
    def validate_ontology_name(cls, value: str) -> str:
        if not ONTOLOGY_NAME_PATTERN.fullmatch(value):
            raise ValueError("ontology_name 仅允许字母、数字、下划线，长度 1-64")
        return value


class ImportPhysicalSource(StrictModel):
    """对象主物理来源；导入时在 YAML 声明的数据源组内解析唯一物理表或 View。"""

    source_type: Literal["mysql", "hive"]
    database: str = Field(..., min_length=1, max_length=128)
    table: str = Field(..., min_length=1, max_length=128)


class ImportExpressionDerivation(StrictModel):
    """对象当前行内的只读表达式派生，不允许关系聚合或 SQL。"""

    kind: Literal["expression"]
    expression: str = Field(..., min_length=1, max_length=4000)


class ImportProperty(StrictModel):
    """对象属性；存储属性必须给出物理列，派生属性不得给列。"""

    property_name: str
    display_name: str = Field(default="", max_length=128)
    description: str = Field(default="", max_length=1024)
    value_type: Literal["String", "Integer", "Decimal", "Boolean", "Date", "DateTime"] = "String"
    physical_column: str | None = Field(default=None, max_length=128)
    derivation: ImportExpressionDerivation | None = None

    @field_validator("property_name")
    @classmethod
    def validate_property_name(cls, value: str) -> str:
        if not API_NAME_PATTERN.fullmatch(value):
            raise ValueError("property_name 仅允许字母、数字、下划线，长度 1-128")
        return value

    @field_validator("physical_column")
    @classmethod
    def validate_physical_column(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized or len(normalized) > 128:
            raise ValueError("physical_column 必须非空且不超过 128 字符")
        return normalized

    @model_validator(mode="after")
    def validate_storage_or_derived(self) -> ImportProperty:
        if self.derivation is not None:
            if self.physical_column is not None:
                raise ValueError(f"派生属性 {self.property_name} 不能指定 physical_column")
            return self
        if self.physical_column is None:
            raise ValueError(f"存储属性 {self.property_name} 必须指定 physical_column")
        return self


class ImportObject(StrictModel):
    """物理表支撑的本体对象类型。"""

    action: Literal["create", "update", "reuse", "auto"]
    object_type_name: str
    display_name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=1024)
    write_mode: Literal["read_only", "action_writable"] = "read_only"
    physical_source: ImportPhysicalSource
    identifier_properties: list[str] = Field(..., min_length=1, max_length=20)
    title_property: str | None = Field(default=None, max_length=128)
    properties: list[ImportProperty] = Field(..., min_length=1, max_length=MAX_PROPERTIES_PER_OBJECT)

    @field_validator("object_type_name")
    @classmethod
    def validate_object_type_name(cls, value: str) -> str:
        if not API_NAME_PATTERN.fullmatch(value):
            raise ValueError("object_type_name 仅允许字母、数字、下划线，长度 1-128")
        return value

    @field_validator("identifier_properties")
    @classmethod
    def validate_identifier_properties(cls, values: list[str]) -> list[str]:
        normalized = [str(value or "").strip() for value in values]
        if any(not API_NAME_PATTERN.fullmatch(value) for value in normalized):
            raise ValueError("identifier_properties 仅允许字母、数字、下划线")
        if len(normalized) != len(set(normalized)):
            raise ValueError("identifier_properties 不能重复")
        return normalized

    @field_validator("title_property")
    @classmethod
    def validate_title_property(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip()
        if not API_NAME_PATTERN.fullmatch(normalized):
            raise ValueError("title_property 仅允许字母、数字、下划线")
        return normalized

    @model_validator(mode="after")
    def validate_property_references(self) -> ImportObject:
        properties = {item.property_name: item for item in self.properties}
        if len(properties) != len(self.properties):
            raise ValueError(f"对象 {self.object_type_name} 的属性名不能重复")
        missing_identifiers = [name for name in self.identifier_properties if name not in properties]
        if missing_identifiers:
            raise ValueError(f"对象 {self.object_type_name} 的标识属性未定义: {', '.join(missing_identifiers)}")
        if self.title_property and self.title_property not in properties:
            raise ValueError(f"对象 {self.object_type_name} 的标题属性未定义: {self.title_property}")
        for name in self.identifier_properties:
            prop = properties[name]
            if prop.derivation is not None:
                raise ValueError(f"对象 {self.object_type_name} 的派生属性不能作为标识: {name}")
            if prop.value_type == "Decimal":
                raise ValueError(f"对象 {self.object_type_name} 的 Decimal 属性不能作为标识: {name}")
        if self.title_property and properties[self.title_property].derivation is not None:
            raise ValueError(f"对象 {self.object_type_name} 的派生属性不能作为标题: {self.title_property}")
        return self


class ImportRelation(StrictModel):
    """对象类型之间的关系定义。"""

    action: Literal["create", "update", "reuse", "auto"]
    relation_type_name: str
    from_object_type_name: str
    to_object_type_name: str
    multiplicity: Literal["many_to_one", "one_to_one"] = "many_to_one"
    from_columns: list[str] = Field(..., min_length=1, max_length=20)
    to_columns: list[str] = Field(..., min_length=1, max_length=20)
    from_display_name: str = Field(default="", max_length=128)
    to_display_name: str = Field(default="", max_length=128)
    from_verbalize: str = Field(default="", max_length=512)
    to_verbalize: str = Field(default="", max_length=512)
    description: str = Field(default="", max_length=1024)

    @field_validator("relation_type_name", "from_object_type_name", "to_object_type_name")
    @classmethod
    def validate_api_names(cls, value: str) -> str:
        if not API_NAME_PATTERN.fullmatch(value):
            raise ValueError("关系名称仅允许字母、数字、下划线，长度 1-128")
        return value

    @field_validator("from_columns", "to_columns")
    @classmethod
    def validate_columns(cls, values: list[str]) -> list[str]:
        normalized = [str(value or "").strip() for value in values]
        if any(not API_NAME_PATTERN.fullmatch(value) for value in normalized):
            raise ValueError("关联列仅允许字母、数字、下划线")
        if len(normalized) != len(set(normalized)):
            raise ValueError("同一侧关联列不能重复")
        return normalized

    @model_validator(mode="after")
    def validate_column_arity(self) -> ImportRelation:
        if len(self.from_columns) != len(self.to_columns):
            raise ValueError(f"关系 {self.relation_type_name} 的 from_columns 与 to_columns 必须等长")
        if (
            self.from_object_type_name == self.to_object_type_name
            and self.multiplicity == "one_to_one"
            and self.from_columns != self.to_columns
        ):
            raise ValueError(f"自关联一对一关系 {self.relation_type_name} 的同名标识列必须一致")
        return self


class OntologyModelingDocument(StrictModel):
    """完整、严格、可计算稳定摘要的物理本体导入文件。"""

    format: Literal["chatdata.ontology-modeling"]
    schema_version: Literal[1]
    datasource_group_name: str = Field(..., min_length=1, max_length=128)
    ontology: ImportOntology
    objects: list[ImportObject] = Field(..., min_length=1, max_length=MAX_OBJECTS)
    relations: list[ImportRelation] = Field(default_factory=list, max_length=MAX_RELATIONS)

    @model_validator(mode="after")
    def validate_document_uniqueness(self) -> OntologyModelingDocument:
        object_names = [item.object_type_name for item in self.objects]
        if len(object_names) != len(set(object_names)):
            raise ValueError("objects 中 object_type_name 不能重复")
        physical_sources = [
            (item.physical_source.source_type, item.physical_source.database, item.physical_source.table)
            for item in self.objects
        ]
        if len(physical_sources) != len(set(physical_sources)):
            raise ValueError("同一导入文件内一张物理表只能支撑一个对象类型")
        relation_names = [item.relation_type_name for item in self.relations]
        if len(relation_names) != len(set(relation_names)):
            raise ValueError("relations 中 relation_type_name 不能重复")
        object_name_set = set(object_names)
        for relation in self.relations:
            endpoints = {relation.from_object_type_name, relation.to_object_type_name}
            missing = sorted(endpoints - object_name_set)
            if missing:
                raise ValueError(f"关系 {relation.relation_type_name} 引用了文件内未定义的对象: {', '.join(missing)}")
        return self

    def canonical_payload(self) -> dict[str, Any]:
        """规范化载荷：仅含契约字段，用于稳定摘要。"""
        return self.model_dump(mode="json", exclude_none=True, by_alias=False)

    def content_digest(self) -> str:
        """文件语义摘要；YAML 排版、注释和键顺序变化不影响摘要。"""
        canonical = json.dumps(
            self.canonical_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """SafeLoader + 重复映射键拒绝，避免后值静默覆盖前值。"""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        if not isinstance(node, yaml.MappingNode):
            raise ModelingImportError("YAML 映射结构非法")
        seen: set[Any] = set()
        for key_node, _value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicated = key in seen
            except TypeError as exc:
                raise ModelingImportError("YAML 映射键必须是标量") from exc
            if duplicated:
                raise ModelingImportError(f"YAML 存在重复键: {key}")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def parse_modeling_document(content: str) -> OntologyModelingDocument:
    """解析并严格校验 YAML 文件。"""
    text = str(content or "")
    if not text.strip():
        raise ModelingImportError("建模文件不能为空")
    if len(text) > MAX_DOCUMENT_CHARS:
        raise ModelingImportError(f"建模文件不能超过 {MAX_DOCUMENT_CHARS // (1024 * 1024)}MB")
    try:
        payload = yaml.load(text, Loader=_UniqueKeySafeLoader)
    except ModelingImportError:
        raise
    except yaml.YAMLError as exc:
        raise ModelingImportError(f"YAML 解析失败: {exc}") from exc
    if not isinstance(payload, dict):
        raise ModelingImportError("建模文件根节点必须是对象")
    try:
        return OntologyModelingDocument.model_validate(payload)
    except ValidationError as exc:
        errors = []
        for item in exc.errors(include_url=False):
            location = ".".join(str(part) for part in item.get("loc") or ())
            errors.append(f"{location}: {item.get('msg')}")
        raise ModelingImportError("建模文件不符合契约: " + "；".join(errors[:20])) from exc


def validate_modeling_content(content: str) -> OntologyModelingDocument:
    """公共入口别名，便于调用方表达“校验文件”。"""
    return parse_modeling_document(content)


__all__ = [
    "FORMAT_NAME",
    "MAX_DOCUMENT_CHARS",
    "SCHEMA_VERSION",
    "ModelingImportError",
    "OntologyModelingDocument",
    "parse_modeling_document",
    "validate_modeling_content",
]
