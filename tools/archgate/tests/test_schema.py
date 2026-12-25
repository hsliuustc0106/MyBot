"""JSON Schema coverage for component.toml."""

from __future__ import annotations

from tools.archgate.schema import load_schema, validate_manifest_data

VALID_MANIFEST: dict[str, object] = {
    "name": "alpha",
    "kind": "library",
    "language": "python",
    "owner": "mybot",
    "summary": "示例组件",
    "interfaces": {"public": ["api"]},
    "state": {"sole_writer": ["runs"]},
    "dependencies": {"allowed": ["beta"]},
    "tests": {"roots": ["tests"]},
}


def test_schema_requires_documented_fields() -> None:
    schema = load_schema()
    required = schema.get("required")
    assert required == [
        "name",
        "kind",
        "language",
        "owner",
        "summary",
        "interfaces",
        "state",
        "dependencies",
        "tests",
    ]


def test_valid_manifest_passes_schema() -> None:
    manifest, errors = validate_manifest_data(VALID_MANIFEST)
    assert errors == []
    assert manifest is not None
    assert manifest.name == "alpha"
    assert manifest.public_interfaces == ("api",)
    assert manifest.sole_writer == ("runs",)
    assert manifest.allowed_dependencies == ("beta",)
    assert manifest.test_roots == ("tests",)


def test_missing_required_field_fails_schema() -> None:
    payload = dict(VALID_MANIFEST)
    del payload["owner"]
    manifest, errors = validate_manifest_data(payload)
    assert manifest is None
    assert errors
    assert any("owner" in error for error in errors)


def test_unknown_field_fails_schema() -> None:
    payload = dict(VALID_MANIFEST)
    payload["extra"] = "nope"
    manifest, errors = validate_manifest_data(payload)
    assert manifest is None
    assert errors
