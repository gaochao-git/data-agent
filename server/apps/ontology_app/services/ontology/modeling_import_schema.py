"""本体建模导入文件契约（只描述业务本体）。

文件保存本体、对象、属性与关系的业务语义，不保存数据源组、物理表、物理列、成员或连接信息；
物理映射由平台对象编辑入口单独维护，导入链路不解析也不校验任何物理来源。
解析阶段严格拒绝未知字段、重复 YAML 键和结构冲突。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

FORMAT_NAME = "chatdata.ontology-modeling"
OBJECT_FORMAT_NAME = "chatdata.ontology-object"
SCHEMA_VERSION: Final = 1
MAX_DOCUMENT_CHARS = 2_000_000
MAX_OBJECTS = 200
MAX_PROPERTIES_PER_OBJECT = 500
MAX_RELATIONS = 500
MAX_OBJECT_FILES = MAX_OBJECTS
MAX_OBJECT_FILE_CHARS = MAX_DOCUMENT_CHARS
MAX_BUNDLE_TOTAL_CHARS = 10_000_000
MAX_OBJECT_REF_CHARS = 256
API_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,128}$")
ENUM_REF_PATTERN = re.compile(r"^[A-Za-z0-9_]+(?::[A-Za-z0-9_]+)?$")
ONTOLOGY_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,64}$")
WINDOWS_DRIVE_PATTERN = re.compile(r"^[A-Za-z]:")


class ModelingImportError(ValueError):
    """建模文件语法或契约校验失败。"""


class StrictModel(BaseModel):
    """导入契约基础模型：禁止未知字段和隐式字段名漂移。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


_REMOVED_FIELDS = {
    "import_mode": "字段 import_mode 已移除：导入模式按本体整体决定（本体不存在则整包新建，已存在则整包覆盖更新），"
    "请从建模文件中删除该字段",
    "action": "字段 action 已移除：导入模式按本体整体决定（本体不存在则整包新建，已存在则整包覆盖更新），"
    "请从建模文件中删除该字段",
    "datasource_group_name": "字段 datasource_group_name 已移除：建模文件只描述业务本体，"
    "数据源组请在平台对象编辑中单独配置",
    "physical_source": "字段 physical_source 已移除：建模文件只描述业务本体，物理表绑定请在平台对象编辑中单独配置",
    "physical_column": "字段 physical_column 已移除：建模文件只描述业务本体，物理列映射请在平台对象编辑中单独配置",
}


def _reject_removed_fields(data: Any) -> Any:
    """已下线字段统一给出明确提示，避免模型继续按旧口径生成建模文件。"""
    if not isinstance(data, dict):
        return data
    for field, message in _REMOVED_FIELDS.items():
        if field in data:
            raise ValueError(message)
    return data


class ImportOntology(StrictModel):
    """本体容器元数据。"""

    ontology_name: str
    display_name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=255)

    @field_validator("ontology_name")
    @classmethod
    def validate_ontology_name(cls, value: str) -> str:
        if not ONTOLOGY_NAME_PATTERN.fullmatch(value):
            raise ValueError("ontology_name 仅允许字母、数字、下划线，长度 1-64")
        return value


class ImportExpressionDerivation(StrictModel):
    """对象当前行内的只读表达式派生，不允许关系聚合或 SQL。"""

    kind: Literal["expression"]
    expression: str = Field(..., min_length=1, max_length=4000)


class ImportProperty(StrictModel):
    """对象属性；存储属性与派生属性二选一，物理列不写在建模文件里。

    枚举属性的取值不在建模文件里重复维护：只引用平台全局枚举（`enum_ref`），
    枚举值由全局枚举/物理列数据字典提供，避免出现第二份口径。
    """

    property_name: str
    display_name: str = Field(default="", max_length=128)
    description: str = Field(default="", max_length=255)
    value_type: Literal["String", "Integer", "Decimal", "Boolean", "Date", "DateTime", "enum"] = "String"
    enum_ref: str | None = Field(default=None, max_length=128)
    derivation: ImportExpressionDerivation | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_removed_fields(cls, data: Any) -> Any:
        return _reject_removed_fields(data)

    @field_validator("property_name")
    @classmethod
    def validate_property_name(cls, value: str) -> str:
        if not API_NAME_PATTERN.fullmatch(value):
            raise ValueError("property_name 仅允许字母、数字、下划线，长度 1-128")
        return value

    @field_validator("enum_ref")
    @classmethod
    def validate_enum_ref(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip()
        if not ENUM_REF_PATTERN.fullmatch(normalized):
            raise ValueError("enum_ref 仅允许字母、数字、下划线，业务域用冒号分隔，长度 1-128")
        return normalized

    @model_validator(mode="after")
    def validate_storage_or_derived(self) -> ImportProperty:
        if self.derivation is not None:
            if self.value_type == "enum" or self.enum_ref is not None:
                raise ValueError(f"派生属性 {self.property_name} 不能是枚举属性")
            return self
        if self.value_type == "enum" and self.enum_ref is None:
            raise ValueError(f"枚举属性 {self.property_name} 必须指定 enum_ref")
        if self.value_type != "enum" and self.enum_ref is not None:
            raise ValueError(f"属性 {self.property_name} 声明了 enum_ref，value_type 必须是 enum")
        return self


class ImportObject(StrictModel):
    """本体对象类型；只描述业务语义，物理来源在平台对象编辑中绑定。"""

    object_type_name: str
    display_name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=255)
    # 主键唯一：只允许一个标识属性，不支持联合主键（在 validator 中给出中文提示）
    identifier_properties: list[str] = Field(..., min_length=1, max_length=20)
    title_property: str | None = Field(default=None, max_length=128)
    properties: list[ImportProperty] = Field(..., min_length=1, max_length=MAX_PROPERTIES_PER_OBJECT)

    @model_validator(mode="before")
    @classmethod
    def reject_removed_fields(cls, data: Any) -> Any:
        return _reject_removed_fields(data)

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
        if len(normalized) > 1:
            raise ValueError("identifier_properties 只能有一个标识属性：主键唯一，不支持联合主键")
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


def _normalize_object_ref(value: str) -> str:
    """对象文件引用只接受 bundle 内相对路径，拒绝任何可越出 bundle 的写法。"""
    raw = str(value or "").strip()
    if not raw:
        raise ModelingImportError("对象文件引用 ref 不能为空")
    if len(raw) > MAX_OBJECT_REF_CHARS:
        raise ModelingImportError(f"对象文件引用 ref 不能超过 {MAX_OBJECT_REF_CHARS} 字符")
    if "\\" in raw or raw.startswith("/") or raw.startswith("~") or WINDOWS_DRIVE_PATTERN.match(raw):
        raise ModelingImportError(f"对象文件引用 ref 必须是相对路径: {raw}")
    if any(segment in {"", ".", ".."} for segment in raw.split("/")):
        raise ModelingImportError(f"对象文件引用 ref 不能包含空段、. 或 ..: {raw}")
    if not raw.lower().endswith((".yaml", ".yml")):
        raise ModelingImportError(f"对象文件引用 ref 必须是 .yaml 或 .yml: {raw}")
    return raw


class ImportObjectRef(StrictModel):
    """主文件里的对象文件引用；对象完整定义在被引用的对象文件内。"""

    ref: str = Field(..., min_length=1, max_length=MAX_OBJECT_REF_CHARS)

    @field_validator("ref")
    @classmethod
    def validate_ref(cls, value: str) -> str:
        return _normalize_object_ref(value)


class OntologyObjectDocument(StrictModel):
    """单个对象的完整定义文件；一个对象只由一个文件定义。

    对象文件由主文件的 `ref` 定位，不需要自描述类型：`format` / `schema_version` 可省略
    （省略即按对象文件解析），只有主文件必须显式声明，用于识别建模包入口。
    """

    format: Literal["chatdata.ontology-object"] = "chatdata.ontology-object"
    schema_version: Literal[1] = SCHEMA_VERSION
    object: ImportObject


class ImportRelation(StrictModel):
    """对象类型之间的关系定义（Foreign key 或 Backing object）。"""

    relation_type_name: str
    from_object_type_name: str
    to_object_type_name: str
    relation_kind: Literal["foreign_key", "backing_object"] = "foreign_key"
    multiplicity: Literal["many_to_one", "one_to_one", "many_to_many"] = "many_to_one"
    from_columns: list[str] = Field(default_factory=list, max_length=20)
    to_columns: list[str] = Field(default_factory=list, max_length=20)
    backing_object_type_name: str = Field(default="", max_length=128)
    left_to_backing_link_type_name: str = Field(default="", max_length=128)
    backing_to_right_link_type_name: str = Field(default="", max_length=128)
    from_display_name: str = Field(default="", max_length=128)
    to_display_name: str = Field(default="", max_length=128)
    from_verbalize: str = Field(default="", max_length=255)
    to_verbalize: str = Field(default="", max_length=255)
    description: str = Field(default="", max_length=255)

    @model_validator(mode="before")
    @classmethod
    def normalize_and_reject_fields(cls, data: Any) -> Any:
        data = _reject_removed_fields(data)
        if (
            isinstance(data, Mapping)
            and data.get("relation_kind") == "backing_object"
            and data.get("multiplicity") in (None, "")
        ):
            return {**data, "multiplicity": "many_to_many"}
        return data

    @field_validator("relation_type_name", "from_object_type_name", "to_object_type_name")
    @classmethod
    def validate_api_names(cls, value: str) -> str:
        if not API_NAME_PATTERN.fullmatch(value):
            raise ValueError("关系名称仅允许字母、数字、下划线，长度 1-128")
        return value

    @field_validator("backing_object_type_name", "left_to_backing_link_type_name", "backing_to_right_link_type_name")
    @classmethod
    def validate_optional_api_names(cls, value: str) -> str:
        if value and not API_NAME_PATTERN.fullmatch(value):
            raise ValueError("对象支撑与前置关系名称仅允许字母、数字、下划线，长度 1-128")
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
        name = self.relation_type_name
        if self.relation_kind == "backing_object":
            return self._validate_backing_shape(name)
        backing_fields = (
            self.backing_object_type_name,
            self.left_to_backing_link_type_name,
            self.backing_to_right_link_type_name,
        )
        if any(backing_fields):
            raise ValueError(f"Foreign key 关系 {name} 不能携带 Backing object 引用字段")
        if not self.from_columns or not self.to_columns:
            raise ValueError(f"Foreign key 关系 {name} 必须指定 from_columns 和 to_columns")
        if self.multiplicity == "many_to_many":
            raise ValueError(f"多对多关系 {name} 请使用 relation_kind: backing_object")
        if len(self.from_columns) != len(self.to_columns):
            raise ValueError(f"关系 {name} 的 from_columns 与 to_columns 必须等长")
        if (
            self.from_object_type_name == self.to_object_type_name
            and self.multiplicity == "one_to_one"
            and self.from_columns != self.to_columns
        ):
            raise ValueError(f"自关联一对一关系 {name} 的同名标识列必须一致")
        return self

    def _validate_backing_shape(self, name: str) -> ImportRelation:
        if self.from_columns or self.to_columns:
            raise ValueError(f"Backing object 关系 {name} 不能指定 from_columns/to_columns")
        if self.multiplicity != "many_to_many":
            raise ValueError(f"Backing object 关系 {name} 的 multiplicity 必须为 many_to_many")
        left, right = self.left_to_backing_link_type_name, self.backing_to_right_link_type_name
        if not self.backing_object_type_name or not left or not right:
            raise ValueError(f"Backing object 关系 {name} 必须指定对象支撑与两条前置关系名称")
        if left == right or name in (left, right):
            raise ValueError(f"Backing object 关系 {name} 与两条前置关系必须使用不同的关系类型")
        return self

    def _validate_link_kinds_in_document(self, relations_by_name: dict[str, ImportRelation]) -> None:
        """前置关系若也在本文件定义，必须是 Foreign key（禁止嵌套 backing 依赖）。"""
        for link_name in (self.left_to_backing_link_type_name, self.backing_to_right_link_type_name):
            linked = relations_by_name.get(link_name)
            if linked is not None and linked.relation_kind != "foreign_key":
                raise ValueError(
                    f"Backing object 关系 {self.relation_type_name} 的前置关系 {link_name} 必须是 Foreign key 关系"
                )


class OntologyModelingDocument(StrictModel):
    """完整、严格、可计算稳定摘要的本体建模导入文件。

    文件只表达业务本体：数据源组、物理表与列映射由平台映射入口单独维护，这里不接收也不校验。
    """

    format: Literal["chatdata.ontology-modeling"]
    schema_version: Literal[1]
    ontology: ImportOntology
    objects: list[ImportObject] = Field(..., min_length=1, max_length=MAX_OBJECTS)
    relations: list[ImportRelation] = Field(default_factory=list, max_length=MAX_RELATIONS)

    @model_validator(mode="before")
    @classmethod
    def reject_removed_fields(cls, data: Any) -> Any:
        return _reject_removed_fields(data)

    @model_validator(mode="after")
    def validate_document_uniqueness(self) -> OntologyModelingDocument:
        object_names = [item.object_type_name for item in self.objects]
        if len(object_names) != len(set(object_names)):
            raise ValueError("objects 中 object_type_name 不能重复")
        relation_names = [item.relation_type_name for item in self.relations]
        if len(relation_names) != len(set(relation_names)):
            raise ValueError("relations 中 relation_type_name 不能重复")
        object_name_set = set(object_names)
        relations_by_name = {item.relation_type_name: item for item in self.relations}
        for relation in self.relations:
            endpoints = {relation.from_object_type_name, relation.to_object_type_name}
            missing = sorted(endpoints - object_name_set)
            if missing:
                raise ValueError(f"关系 {relation.relation_type_name} 引用了文件内未定义的对象: {', '.join(missing)}")
            if relation.relation_kind == "backing_object":
                relation._validate_link_kinds_in_document(relations_by_name)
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


def _ensure_document_text(content: str, label: str = "建模文件") -> str:
    text = str(content or "")
    if not text.strip():
        raise ModelingImportError(f"{label}不能为空")
    if len(text) > MAX_DOCUMENT_CHARS:
        raise ModelingImportError(f"{label}不能超过 {MAX_DOCUMENT_CHARS // (1024 * 1024)}MB")
    return text


def _load_yaml_mapping(text: str, label: str = "建模文件") -> Any:
    try:
        return yaml.load(text, Loader=_UniqueKeySafeLoader)
    except ModelingImportError:
        raise
    except yaml.YAMLError as exc:
        raise ModelingImportError(f"{label} YAML 解析失败: {exc}") from exc


def _format_validation_errors(exc: ValidationError) -> str:
    errors = []
    for item in exc.errors(include_url=False):
        location = ".".join(str(part) for part in item.get("loc") or ())
        errors.append(f"{location}: {item.get('msg')}")
    return "；".join(errors[:20])


def _normalize_bundle_files(files: Mapping[str, str] | None) -> dict[str, str]:
    """校验 bundle 附带的文件集合；这里不做路径拼接，只按提交的键查找。"""
    if not files:
        return {}
    if len(files) > MAX_OBJECT_FILES:
        raise ModelingImportError(f"一次最多提交 {MAX_OBJECT_FILES} 个对象文件")
    normalized: dict[str, str] = {}
    total_chars = 0
    for raw_path, raw_content in files.items():
        path = str(raw_path or "").strip()
        text = str(raw_content or "")
        if not path:
            raise ModelingImportError("对象文件路径不能为空")
        if len(text) > MAX_OBJECT_FILE_CHARS:
            raise ModelingImportError(f"对象文件 {path} 不能超过 {MAX_OBJECT_FILE_CHARS} 字符")
        total_chars += len(text)
        normalized[path] = text
    if total_chars > MAX_BUNDLE_TOTAL_CHARS:
        raise ModelingImportError(f"对象文件总大小不能超过 {MAX_BUNDLE_TOTAL_CHARS} 字符")
    return normalized


def _resolve_object_ref_file(ref: str, files: Mapping[str, str]) -> str:
    """优先按相对路径匹配；只提交了文件名时按唯一同名文件回退。"""
    if ref in files:
        return files[ref]
    basename = ref.rsplit("/", 1)[-1]
    candidates = sorted(path for path in files if path.rsplit("/", 1)[-1] == basename)
    if not candidates:
        raise ModelingImportError(f"对象文件未提交: {ref}")
    if len(candidates) > 1:
        raise ModelingImportError(f"对象文件引用 {ref} 存在多个同名文件: {', '.join(candidates)}")
    return files[candidates[0]]


def parse_object_document(content: str, *, source: str = "") -> ImportObject:
    """解析单个对象文件；source 仅用于报错定位。"""
    label = f"对象文件 {source}" if source else "对象文件"
    payload = _load_yaml_mapping(_ensure_document_text(content, label), label)
    if not isinstance(payload, dict):
        raise ModelingImportError(f"{label} 根节点必须是对象")
    try:
        document = OntologyObjectDocument.model_validate(payload)
    except ValidationError as exc:
        raise ModelingImportError(f"{label} 不符合对象文件契约: {_format_validation_errors(exc)}") from exc
    return document.object


def _merge_object_refs(payload: dict[str, Any], files: Mapping[str, str]) -> dict[str, Any]:
    """把主文件 objects 中的 ref 展开成对象完整定义；其余条目原样保留。"""
    if payload.get("format") == OBJECT_FORMAT_NAME or ("object" in payload and "objects" not in payload):
        raise ModelingImportError("提交的正文是单个对象文件；主文件必须是 chatdata.ontology-modeling")
    entries = payload.get("objects")
    if not isinstance(entries, list) or not entries:
        return payload
    merged: list[Any] = []
    used_refs: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or "ref" not in entry:
            merged.append(entry)
            continue
        try:
            ref = ImportObjectRef.model_validate(entry).ref
        except ValidationError as exc:
            raise ModelingImportError(f"对象引用不符合契约: {_format_validation_errors(exc)}") from exc
        if ref in used_refs:
            raise ModelingImportError(f"对象文件被重复引用: {ref}")
        used_refs.add(ref)
        resolved = parse_object_document(_resolve_object_ref_file(ref, files), source=ref)
        merged.append(resolved.model_dump(mode="json", exclude_none=True))
    return {**payload, "objects": merged}


def parse_modeling_document(
    content: str,
    files: Mapping[str, str] | None = None,
) -> OntologyModelingDocument:
    """解析并严格校验主文件；files 为 bundle 中被主文件引用的对象文件正文。"""
    payload = _load_yaml_mapping(_ensure_document_text(content))
    if not isinstance(payload, dict):
        raise ModelingImportError("建模文件根节点必须是对象")
    merged = _merge_object_refs(payload, _normalize_bundle_files(files))
    try:
        return OntologyModelingDocument.model_validate(merged)
    except ValidationError as exc:
        raise ModelingImportError("建模文件不符合契约: " + _format_validation_errors(exc)) from exc


def validate_modeling_content(
    content: str,
    files: Mapping[str, str] | None = None,
) -> OntologyModelingDocument:
    """公共入口别名，便于调用方表达“校验文件”。"""
    return parse_modeling_document(content, files)


__all__ = [
    "FORMAT_NAME",
    "MAX_BUNDLE_TOTAL_CHARS",
    "MAX_DOCUMENT_CHARS",
    "MAX_OBJECT_FILES",
    "MAX_OBJECT_FILE_CHARS",
    "OBJECT_FORMAT_NAME",
    "SCHEMA_VERSION",
    "ImportObjectRef",
    "ModelingImportError",
    "OntologyModelingDocument",
    "OntologyObjectDocument",
    "parse_modeling_document",
    "parse_object_document",
    "validate_modeling_content",
]
