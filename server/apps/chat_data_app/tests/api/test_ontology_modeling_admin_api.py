"""本体建模 zip 导入接口测试：只接受带建模契约的压缩包。"""

from __future__ import annotations

import io
import zipfile
from unittest.mock import AsyncMock

import pytest

from apps.chat_data_app.routers import ontology_modeling_admin as routes
from apps.chat_data_app.services.ontology.modeling_bundle_zip import (
    MAX_ARCHIVE_BYTES,
    extract_modeling_bundle,
)
from apps.chat_data_app.services.ontology.modeling_import_schema import ModelingImportError

_PREVIEW_URL = "/api/chatdata/admin/meta/ontology/modeling/preview-zip"
_APPLY_URL = "/api/chatdata/admin/meta/ontology/modeling/apply-zip"

_MAIN = "format: chatdata.ontology-modeling\nontology:\n  code: demo\n"
_OBJECT = "format: chatdata.ontology-object\nobject_type_name: account\n"


def _zip_bytes(files: dict[str, str], *, root: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            archive.writestr(f"{root}/{path}" if root else path, content)
    return buffer.getvalue()


def _post(client, url, payload, headers, *, data=None, name="bundle.zip"):
    return client.post(
        url,
        files={"file": (name, payload, "application/zip")},
        data=data or {},
        headers=headers,
    )


def test_preview_reads_bundle_from_zip(client, auth_headers, monkeypatch):
    model = AsyncMock(return_value={"digest": "a" * 64, "objects": [], "relations": []})
    monkeypatch.setattr(routes.modeling_import_service, "preview_async", model)
    payload = _zip_bytes({"main.yaml": _MAIN, "objects/account.yaml": _OBJECT}, root="demo-ontology")

    response = _post(client, _PREVIEW_URL, payload, auth_headers)

    assert response.status_code == 200
    assert response.json()["data"]["digest"] == "a" * 64
    content, files = model.await_args.args
    assert content == _MAIN
    assert files == {"objects/account.yaml": _OBJECT}


def test_preview_rejects_non_zip_filename(client, auth_headers, monkeypatch):
    model = AsyncMock()
    monkeypatch.setattr(routes.modeling_import_service, "preview_async", model)

    response = _post(client, _PREVIEW_URL, _zip_bytes({"main.yaml": _MAIN}), auth_headers, name="bundle.yaml")

    assert response.json()["code"] == 40080
    assert "只支持 .zip" in response.json()["msg"]
    model.assert_not_awaited()


def test_preview_rejects_invalid_zip_bytes(client, auth_headers):
    response = _post(client, _PREVIEW_URL, b"not a zip", auth_headers)

    assert response.json()["status"] == "error"
    assert response.json()["code"] == 40080


def test_preview_rejects_missing_main_file(client, auth_headers):
    response = _post(client, _PREVIEW_URL, _zip_bytes({"objects/account.yaml": _OBJECT}), auth_headers)

    assert "未找到建模主文件" in response.json()["msg"]


def test_preview_rejects_multiple_main_files(client, auth_headers):
    payload = _zip_bytes({"a.yaml": _MAIN, "b.yaml": _MAIN, "objects/account.yaml": _OBJECT})

    response = _post(client, _PREVIEW_URL, payload, auth_headers)

    assert "只能包含一个建模主文件" in response.json()["msg"]


def test_preview_rejects_unknown_yaml(client, auth_headers):
    payload = _zip_bytes({"main.yaml": _MAIN, "objects/account.yaml": _OBJECT, "notes/readme.yaml": "hello: world\n"})

    response = _post(client, _PREVIEW_URL, payload, auth_headers)

    assert "无法识别的建模文件" in response.json()["msg"]


def test_preview_ignores_non_yaml_entries(client, auth_headers, monkeypatch):
    model = AsyncMock(return_value={"digest": "a" * 64})
    monkeypatch.setattr(routes.modeling_import_service, "preview_async", model)
    payload = _zip_bytes({"main.yaml": _MAIN, "objects/account.yaml": _OBJECT, "README.md": "# demo\n"})

    response = _post(client, _PREVIEW_URL, payload, auth_headers)

    assert response.status_code == 200
    assert model.await_args.args[1] == {"objects/account.yaml": _OBJECT}


def test_apply_passes_digest_and_operator(client, auth_headers, monkeypatch):
    model = AsyncMock(return_value={"digest": "a" * 64, "objects": [], "relations": []})
    monkeypatch.setattr(routes.modeling_import_service, "apply_async", model)

    response = _post(
        client,
        _APPLY_URL,
        _zip_bytes({"main.yaml": _MAIN}),
        auth_headers,
        data={"expected_digest": "a" * 64},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert model.await_args.kwargs["expected_digest"] == "a" * 64
    assert model.await_args.kwargs["operator"] == "user_a"
    assert model.await_args.kwargs["operator_name"] == "测试用户"


def test_preview_maps_invalid_file_to_business_error(client, auth_headers, monkeypatch):
    monkeypatch.setattr(
        routes.modeling_import_service,
        "preview_async",
        AsyncMock(side_effect=ValueError("建模文件不符合契约")),
    )

    response = _post(client, _PREVIEW_URL, _zip_bytes({"main.yaml": _MAIN}), auth_headers)

    payload = response.json()
    assert response.status_code == 200
    assert payload["status"] == "error"
    assert payload["code"] == 40080
    assert payload["msg"] == "建模文件不符合契约"


def test_extract_bundle_rejects_oversized_archive():
    with pytest.raises(ModelingImportError, match="不能超过"):
        extract_modeling_bundle(b"x" * (MAX_ARCHIVE_BYTES + 1))


def test_extract_bundle_rejects_path_traversal():
    payload = _zip_bytes({"main.yaml": _MAIN, "../evil.yaml": _OBJECT})

    content, files = extract_modeling_bundle(payload)

    assert content == _MAIN
    assert files == {}
