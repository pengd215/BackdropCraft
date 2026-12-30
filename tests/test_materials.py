from __future__ import annotations

import json
import ntpath
from copy import deepcopy

import pytest
from pydantic import ValidationError

from backdropcraft import materials
from backdropcraft.errors import AppError
from backdropcraft.materials import resolve_directories, validate_relative_path
from backdropcraft.plan_models import PlanRequest, ScanRequest

MATERIALS = ("background", "logo", "watermark")
TOP_LEVEL_FIELDS = (
    "source",
    "output_root",
    "material_mode",
    "globals",
    "overrides",
    "ratio",
    "output_format",
    "skip_policy",
    "expected_capabilities_revision",
)
UNSAFE_PATHS = [
    "",
    "/",
    "/目录",
    "//server/share",
    "C:/目录",
    "C:目录",
    "目录:stream",
    "目录/子:stream",
    "目录\\子目录",
    "\\目录",
    "\\\\server\\share",
    "\\\\?\\C:\\目录",
    "目录//子目录",
    "目录/",
    "./目录",
    "目录/.",
    "目录/./子目录",
    "..",
    "../目录",
    "目录/..",
    "目录/../子目录",
    "目录/子\x00目录",
    "目录/子\n目录",
    "目录/子\t目录",
    "目录/子\x7f目录",
    "目录/子*目录",
    "目录/子?目录",
    "目录/子|目录",
    "目录/子<目录",
    "目录/子>目录",
    '目录/子"目录',
    "目录/尾随.",
    "目录/尾随 ",
    "CON",
    "目录/nul.txt",
    "目录/COM1",
    "目录/LPT¹.txt",
]


def solid(color="#FFFFFF"):
    return {"kind": "solid", "color": color}


def asset(identifier):
    return {"asset_id": identifier}


def setting(value):
    return {"mode": "set", "value": value}


@pytest.fixture
def plan_data():
    return {
        "source": {"kind": "folder", "scan_id": "scn_demo_01"},
        "output_root": "E:\\商品成品",
        "material_mode": "per_directory",
        "globals": {
            "background": solid(),
            "logo": asset("global_logo"),
            "watermark": asset("global_watermark"),
        },
        "overrides": [],
        "ratio": "4:3",
        "brightness": 100,
        "output_format": "png",
        "skip_policy": "never",
        "expected_capabilities_revision": 1,
    }


def make_directories(paths):
    """Build a deterministic parent-first manifest, including empty directories."""
    records = []
    by_path = {}
    for index, path in enumerate(paths):
        parent = None if path == "." else path.rpartition("/")[0] or "."
        record = {
            "relative_path": path,
            "parent_path": parent,
            "depth": 0 if parent is None else by_path[parent]["depth"] + 1,
            "direct_image_count": index % 3,
            "subtree_image_count": index % 3,
        }
        records.append(record)
        by_path[path] = record
    for record in reversed(records):
        if record["parent_path"] is not None:
            by_path[record["parent_path"]]["subtree_image_count"] += record["subtree_image_count"]
    return records


@pytest.fixture
def directories():
    return make_directories(
        [
            ".",
            "女装",
            "女装/活动款",
            "女装/活动款/上新",
            "女装/活动款/上新/精选",
            "女装/活动款/上新/精选/夏季",
            "女装/活动款2",
            "男装",
            "男装/活动款",
            "空目录",
        ]
    )


def resolve_plan(directories, data):
    dumped = PlanRequest.model_validate(data).model_dump()
    return resolve_directories(directories, dumped["globals"], dumped["overrides"])


def assert_override_error(directories, globals_, overrides, index, reason):
    before = deepcopy((directories, globals_, overrides))
    with pytest.raises(AppError) as caught:
        resolve_directories(directories, globals_, overrides)
    error = caught.value
    assert error.code == "VALIDATION_ERROR"
    assert error.status == 422
    assert error.details == [{"field": f"/overrides/{index}/relative_path", "reason": reason}]
    assert error.message
    assert not error.retryable
    assert (directories, globals_, overrides) == before


@pytest.mark.parametrize("value", ["x", "x" * 4096, "E:\\中文 原图"])
def test_scan_request_valid(value):
    assert ScanRequest(input_root=value).model_dump() == {
        "input_root": value,
        "product_mode": False,
        "auto_number": True,
        "start_number": 1,
    }


@pytest.mark.parametrize("value", [None, 1, True, 1.0, b"root", [], {}, "", "x" * 4097])
def test_scan_request_invalid(value):
    with pytest.raises(ValidationError):
        ScanRequest(input_root=value)


@pytest.mark.parametrize("data", [{}, {"input_root": "root", "extra": True}])
def test_scan_request_required_and_no_extra(data):
    with pytest.raises(ValidationError):
        ScanRequest.model_validate(data)


@pytest.mark.parametrize("field", TOP_LEVEL_FIELDS)
@pytest.mark.parametrize("null", [False, True], ids=["missing", "null"])
def test_plan_all_top_level_fields_required_non_null(plan_data, field, null):
    if null:
        plan_data[field] = None
    else:
        del plan_data[field]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("source", ["folder", "single"])
@pytest.mark.parametrize("material_mode", ["uniform", "per_directory"])
@pytest.mark.parametrize("has_overrides", [False, True])
def test_source_material_mode_matrix(plan_data, source, material_mode, has_overrides):
    plan_data["source"] = (
        {"kind": "folder", "scan_id": "scn"}
        if source == "folder"
        else {"kind": "single", "upload_id": "upl"}
    )
    plan_data["material_mode"] = material_mode
    plan_data["overrides"] = [{"relative_path": "女装"}] if has_overrides else []
    valid = not (
        (source == "single" and material_mode != "uniform")
        or (material_mode == "uniform" and has_overrides)
    )
    if valid:
        model = PlanRequest.model_validate(plan_data)
        assert model.model_dump()["source"] == plan_data["source"]
    else:
        with pytest.raises(ValidationError):
            PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize(
    "source",
    [
        {},
        {"scan_id": "scn"},
        {"kind": "folder"},
        {"kind": "single"},
        {"kind": "folder", "upload_id": "upl"},
        {"kind": "single", "scan_id": "scn"},
        {"kind": "folder", "scan_id": "scn", "upload_id": "upl"},
        {"kind": "single", "scan_id": "scn", "upload_id": "upl"},
        {"kind": "Folder", "scan_id": "scn"},
        {"kind": "other", "scan_id": "scn"},
        {"kind": None, "scan_id": "scn"},
        {"kind": 1, "scan_id": "scn"},
        [],
        "folder",
    ],
)
def test_source_discriminator_rejects_invalid(plan_data, source):
    plan_data.update(source=source, material_mode="uniform")
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("kind,id_field", [("folder", "scan_id"), ("single", "upload_id")])
@pytest.mark.parametrize("value", [None, "", 1, True, b"id", [], {}])
def test_source_identifier_strict(plan_data, kind, id_field, value):
    plan_data.update(source={"kind": kind, id_field: value}, material_mode="uniform")
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("field", MATERIALS)
def test_globals_all_fields_required(plan_data, field):
    del plan_data["globals"][field]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("logo", [None, asset("logo")])
@pytest.mark.parametrize("watermark", [None, asset("watermark")])
@pytest.mark.parametrize("background", [solid(), {"kind": "image", "asset_id": "bg"}])
def test_globals_valid_matrix(plan_data, logo, watermark, background):
    plan_data["globals"] = {"background": background, "logo": logo, "watermark": watermark}
    assert PlanRequest.model_validate(plan_data).model_dump() == {
        **plan_data,
        "product_mode": False,
        "products": None,
        "repair_path": None,
        "engine": "local",
    }
    assert PlanRequest.model_validate_json(json.dumps(plan_data)).model_dump() == {
        **plan_data,
        "product_mode": False,
        "products": None,
        "repair_path": None,
        "engine": "local",
    }


@pytest.mark.parametrize("field", ["logo", "watermark"])
@pytest.mark.parametrize(
    "value", [1, True, "asset", [], {}, {"asset_id": None}, {"asset_id": "", "kind": "image"}]
)
def test_globals_overlay_invalid_shape(plan_data, field, value):
    plan_data["globals"][field] = value
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize(
    "background",
    [
        None,
        {},
        [],
        "#FFFFFF",
        {"color": "#FFFFFF"},
        {"kind": "solid"},
        {"kind": "solid", "color": "#FFFFFF", "asset_id": "bg"},
        {"kind": "image"},
        {"kind": "image", "asset_id": "bg", "color": "#FFFFFF"},
        {"kind": "Solid", "color": "#FFFFFF"},
        {"kind": "none"},
        {"kind": True, "color": "#FFFFFF"},
    ],
)
@pytest.mark.parametrize("location", ["global", "override"])
def test_background_discriminator(plan_data, background, location):
    if location == "global":
        plan_data["globals"]["background"] = background
    else:
        plan_data["overrides"] = [{"relative_path": "女装", "background": setting(background)}]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("color", ["#000000", "#FFFFFF", "#aBcD09"])
def test_solid_colors_accepted_unchanged(plan_data, color):
    plan_data["globals"]["background"] = solid(color)
    assert PlanRequest.model_validate(plan_data).globals.background.color == color


@pytest.mark.parametrize(
    "color",
    [
        None,
        123456,
        b"#FFFFFF",
        "#fff",
        "#FFFFFFFF",
        "FFFFFF",
        "red",
        "#GG0000",
        " #FFFFFF",
        "#FFFFFF ",
        "#FFFFFF\n",
        "#１２３４５６",
        "x#FFFFFF",
        "#FFFFFFx",
    ],
)
def test_solid_color_strict_rgb(plan_data, color):
    plan_data["globals"]["background"] = solid(color)
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("material", MATERIALS)
@pytest.mark.parametrize("mode", ["inherit", "set", "none"])
def test_override_field_mode_matrix(plan_data, material, mode):
    value = solid("#123456") if material == "background" else asset("overlay")
    rule = setting(value) if mode == "set" else {"mode": mode}
    plan_data["overrides"] = [{"relative_path": "女装", material: rule}]
    if material == "background" and mode == "none":
        with pytest.raises(ValidationError):
            PlanRequest.model_validate(plan_data)
    else:
        dumped = PlanRequest.model_validate(plan_data).model_dump()
        assert dumped["overrides"][0][material] == rule
        for other in set(MATERIALS) - {material}:
            assert dumped["overrides"][0][other] == {"mode": "inherit"}


@pytest.mark.parametrize("material", MATERIALS)
@pytest.mark.parametrize(
    "rule",
    [
        None,
        "inherit",
        [],
        {},
        {"mode": None},
        {"mode": True},
        {"mode": "INHERIT"},
        {"mode": "unknown"},
        {"mode": "set"},
        {"mode": "set", "value": None},
        {"mode": "set", "value": {}},
        {"mode": "set", "value": "asset"},
        {"mode": "set", "value": []},
        {"mode": "inherit", "value": None},
        {"mode": "inherit", "value": asset("id")},
        {"mode": "none", "value": None},
        {"mode": "none", "value": asset("id")},
    ],
)
def test_override_invalid_field_states(plan_data, material, rule):
    plan_data["overrides"] = [{"relative_path": "女装", material: rule}]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


def test_omitted_overrides_dump_as_inherit_with_independent_defaults(plan_data):
    plan_data["overrides"] = [{"relative_path": "女装"}, {"relative_path": "男装"}]
    first = PlanRequest.model_validate(plan_data)
    second = PlanRequest.model_validate(plan_data)
    assert first.overrides[0].model_dump() == {
        "relative_path": "女装",
        **{name: {"mode": "inherit"} for name in MATERIALS},
    }
    assert first.overrides[0].logo is not first.overrides[1].logo
    assert first.overrides[0].logo is not first.overrides[0].watermark
    assert first.overrides[0].logo is not second.overrides[0].logo
    assert plan_data["overrides"] == [{"relative_path": "女装"}, {"relative_path": "男装"}]


@pytest.mark.parametrize(
    "location",
    [
        (),
        ("source",),
        ("globals",),
        ("globals", "background"),
        ("globals", "logo"),
        ("globals", "watermark"),
        ("overrides", 0),
        ("overrides", 0, "background"),
        ("overrides", 0, "background", "value"),
        ("overrides", 0, "logo"),
        ("overrides", 0, "logo", "value"),
        ("overrides", 0, "watermark"),
        ("overrides", 0, "watermark", "value"),
    ],
)
def test_all_nested_models_forbid_extra_fields(plan_data, location):
    plan_data["overrides"] = [
        {
            "relative_path": "女装",
            "background": setting(solid()),
            "logo": setting(asset("logo")),
            "watermark": setting(asset("watermark")),
        }
    ]
    target = plan_data
    for key in location:
        target = target[key]
    target["opacity"] = 0.5
    with pytest.raises(ValidationError) as caught:
        PlanRequest.model_validate(plan_data)
    assert any(error["type"] == "extra_forbidden" for error in caught.value.errors())


@pytest.mark.parametrize("material", MATERIALS)
@pytest.mark.parametrize("value", [None, "", True, 123, 1.5, b"asset", [], {}])
@pytest.mark.parametrize("location", ["global", "override"])
def test_all_asset_ids_are_strict_nonempty_strings(plan_data, material, value, location):
    reference = asset(value)
    if material == "background":
        reference["kind"] = "image"
    if location == "global":
        plan_data["globals"][material] = reference
    else:
        plan_data["overrides"] = [{"relative_path": "女装", material: setting(reference)}]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("revision", [True, False, 0, -1, "1", 1.0, None, [], {}, float("inf")])
def test_capabilities_revision_strict_positive_integer(plan_data, revision):
    plan_data["expected_capabilities_revision"] = revision
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("revision", [1, 2, 2**63])
def test_capabilities_revision_positive_integer(plan_data, revision):
    plan_data["expected_capabilities_revision"] = revision
    assert PlanRequest.model_validate(plan_data).expected_capabilities_revision == revision


@pytest.mark.parametrize("ratio", ["original", "1:1", "4:3"])
def test_enabled_ratio_and_output_policies(plan_data, ratio):
    plan_data["ratio"] = ratio
    assert PlanRequest.model_validate(plan_data).model_dump() == {
        **plan_data,
        "product_mode": False,
        "products": None,
        "repair_path": None,
        "engine": "local",
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("ratio", "5:4"),
        ("ratio", "3:4"),
        ("ratio", 4 / 3),
        ("ratio", b"original"),
        ("brightness", 49),
        ("brightness", 201),
        ("brightness", 1.5),
        ("brightness", "100"),
        ("output_format", "jpg"),
        ("output_format", "PNG"),
        ("output_format", b"png"),
        ("skip_policy", "verified_match"),
        ("skip_policy", "always"),
        ("skip_policy", True),
        ("skip_policy", b"never"),
        ("material_mode", "directory"),
        ("material_mode", True),
        ("output_root", ""),
        ("output_root", "x" * 4097),
        ("output_root", 1),
        ("output_root", b"E:/output"),
        ("overrides", {}),
        ("overrides", ()),
        ("overrides", [None]),
        ("overrides", ["女装"]),
        ("globals", []),
        ("globals", "global"),
    ],
)
def test_plan_invalid_field_types_and_enums(plan_data, field, value):
    plan_data[field] = value
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize(
    "value", [".", "目录", "女装/活动款", "含 空格/文件夹.名称", "a/...b", "ＣＯＮ"]
)
def test_relative_path_returns_exact_input(value):
    assert validate_relative_path(value) == value


@pytest.mark.parametrize("value", UNSAFE_PATHS + [None, 1, True, b"directory", [], {}])
def test_relative_path_rejects_without_correction(value):
    with pytest.raises(ValueError):
        validate_relative_path(value)


@pytest.mark.parametrize("value", UNSAFE_PATHS + [".", None, 1, True, b"dir", [], {}])
def test_model_rejects_unsafe_override_path(plan_data, value):
    plan_data["overrides"] = [{"relative_path": value}]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


@pytest.mark.parametrize("value", UNSAFE_PATHS + [None, 1, True, b"dir", [], {}])
def test_resolver_invalid_path_is_app_error(directories, plan_data, value):
    assert_override_error(
        directories, plan_data["globals"], [{"relative_path": value}], 0, "invalid_relative_path"
    )


@pytest.mark.parametrize("override", [{}, {"relative_path": "."}])
def test_resolver_missing_or_root_target(directories, plan_data, override):
    reason = "root_override" if override else "invalid_relative_path"
    assert_override_error(directories, plan_data["globals"], [override], 0, reason)


@pytest.mark.parametrize("path", ["不存在", "活动款", "女装/活动", "女装2", "女装/活动款/不存在"])
def test_resolver_requires_exact_existing_directory(directories, plan_data, path):
    assert_override_error(
        directories, plan_data["globals"], [{"relative_path": path}], 0, "directory_not_found"
    )


def test_duplicate_overrides_rejected_by_model_and_resolver(directories, plan_data):
    plan_data["overrides"] = [{"relative_path": "女装"}, {"relative_path": "女装"}]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)
    assert_override_error(
        directories, plan_data["globals"], plan_data["overrides"], 1, "duplicate_override"
    )


def test_deep_independent_inheritance_disable_reset_and_sibling_names(directories, plan_data):
    a = "女装"
    b = f"{a}/活动款"
    c = f"{b}/上新"
    d = f"{c}/精选"
    e = f"{d}/夏季"
    blue = solid("#CCE8FF")
    image = {"kind": "image", "asset_id": "background_c"}
    logo = asset("logo_d")
    watermark = asset("watermark_c")
    plan_data["overrides"] = [
        # Request order must not control inheritance; manifest parent order does.
        {"relative_path": e, "watermark": {"mode": "none"}},
        {"relative_path": d, "logo": setting(logo)},
        {"relative_path": c, "background": setting(image), "watermark": setting(watermark)},
        {"relative_path": b, "background": {"mode": "inherit"}, "logo": {"mode": "none"}},
        {"relative_path": a, "background": setting(blue), "watermark": {"mode": "none"}},
    ]
    result = resolve_plan(directories, plan_data)
    default = (
        solid(),
        asset("global_logo"),
        asset("global_watermark"),
        "global",
        "global",
        "global",
    )
    expected = {
        ".": default,
        a: (blue, asset("global_logo"), None, a, "global", a),
        b: (blue, None, None, a, b, a),
        c: (image, None, watermark, c, b, c),
        d: (image, logo, watermark, c, d, c),
        e: (image, logo, None, c, d, e),
        "女装/活动款2": (blue, asset("global_logo"), None, a, "global", a),
        "男装": default,
        "男装/活动款": default,
        "空目录": default,
    }
    assert [record["relative_path"] for record in result] == list(expected)
    for record, scan_record in zip(result, directories, strict=True):
        values = expected[record["relative_path"]]
        assert record == {
            "relative_path": scan_record["relative_path"],
            "parent_path": scan_record["parent_path"],
            "direct_item_count": scan_record["direct_image_count"],
            "subtree_item_count": scan_record["subtree_image_count"],
            "effective": dict(zip(MATERIALS, values[:3], strict=True)),
            "inherited_from": dict(zip(MATERIALS, values[3:], strict=True)),
        }


def test_global_null_and_explicit_none_have_different_provenance(directories, plan_data):
    plan_data["globals"].update(logo=None, watermark=None)
    plan_data["overrides"] = [{"relative_path": "女装", "logo": {"mode": "none"}}]
    result = {record["relative_path"]: record for record in resolve_plan(directories, plan_data)}
    assert result["女装/活动款"]["effective"] == plan_data["globals"]
    assert result["女装/活动款"]["inherited_from"] == {
        "background": "global",
        "logo": "女装",
        "watermark": "global",
    }
    assert result["男装/活动款"]["inherited_from"] == dict.fromkeys(MATERIALS, "global")


def test_empty_and_uniform_overrides_inherit_globals(directories, plan_data):
    plan_data["material_mode"] = "uniform"
    result = resolve_plan(directories, plan_data)
    assert len(result) == len(directories)
    for record in result:
        assert record["effective"] == plan_data["globals"]
        assert record["inherited_from"] == dict.fromkeys(MATERIALS, "global")
    assert resolve_directories([], plan_data["globals"], []) == []


def test_inputs_and_other_output_records_are_not_mutated(directories, plan_data):
    plan_data["overrides"] = [{"relative_path": "女装", "logo": setting(asset("local"))}]
    original = deepcopy((directories, plan_data))
    dumped = PlanRequest.model_validate(plan_data).model_dump()
    dump_before = deepcopy(dumped)
    result = resolve_directories(directories, dumped["globals"], dumped["overrides"])
    assert (directories, plan_data) == original
    assert dumped == dump_before
    untouched = deepcopy(result)
    result[0]["effective"]["background"]["color"] = "#000000"
    result[1]["effective"]["logo"]["asset_id"] = "changed"
    result[1]["inherited_from"]["logo"] = "changed"
    assert result[2:] == untouched[2:]
    assert dumped == dump_before
    assert (directories, plan_data) == original
    # Aliasing must be absent in both directions, including set-rule values.
    dumped["globals"]["watermark"]["asset_id"] = "input_changed"
    dumped["overrides"][0]["logo"]["value"]["asset_id"] = "input_changed"
    assert result[2:] == untouched[2:]


def test_windows_matching_uses_normcase_and_manifest_spelling(monkeypatch, plan_data):
    monkeypatch.setattr(materials.os.path, "normcase", ntpath.normcase)
    directories = make_directories(
        [
            ".",
            "Products",
            "Products/Sale",
            "Products/Sale/Deep",
            "Products/Sales",
            "Other",
            "Other/Sale",
            "Straße",
            "STRASSE",
        ]
    )
    plan_data["overrides"] = [
        {"relative_path": "pRODUCTS/sALE", "logo": {"mode": "none"}},
        {"relative_path": "straße", "watermark": {"mode": "none"}},
        {"relative_path": "strasse", "logo": {"mode": "none"}},
    ]
    result = {record["relative_path"]: record for record in resolve_plan(directories, plan_data)}
    for path in ("Products/Sale", "Products/Sale/Deep"):
        assert result[path]["effective"]["logo"] is None
        assert result[path]["inherited_from"]["logo"] == "Products/Sale"
    for path in ("Products", "Products/Sales", "Other/Sale"):
        assert result[path]["effective"]["logo"] == asset("global_logo")
    # lower/normcase semantics, not Unicode casefold (which merges these names).
    assert result["Straße"]["effective"]["logo"] == asset("global_logo")
    assert result["STRASSE"]["effective"]["watermark"] == asset("global_watermark")
    plan_data["overrides"].append({"relative_path": "PRODUCTS/SALE"})
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)
    assert_override_error(
        directories, plan_data["globals"], plan_data["overrides"], 3, "duplicate_override"
    )


def test_ambiguous_scan_directory_case_is_rejected(monkeypatch, plan_data):
    monkeypatch.setattr(materials.os.path, "normcase", ntpath.normcase)
    directories = make_directories([".", "Products", "products"])
    with pytest.raises(AppError) as caught:
        resolve_directories(directories, plan_data["globals"], [])
    assert caught.value.code == "VALIDATION_ERROR"
    assert caught.value.status == 422
    assert caught.value.details == [
        {"field": "/directories/2/relative_path", "reason": "ambiguous_directory"}
    ]


def test_model_validation_does_not_mutate_inputs(plan_data):
    plan_data["overrides"] = [{"relative_path": "女装"}]
    original = deepcopy(plan_data)
    model = PlanRequest.model_validate(plan_data)
    model.globals.logo.asset_id = "changed"
    assert plan_data == original
    plan_data["overrides"][0]["watermark"] = None
    invalid = deepcopy(plan_data)
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)
    assert plan_data == invalid


@pytest.mark.parametrize("engine", ["local", "fal", "photoroom"])
def test_plan_engine_accepts_local_and_configured_providers(plan_data, engine):
    plan_data["engine"] = engine
    assert PlanRequest.model_validate(plan_data).engine == engine


@pytest.mark.parametrize("value", ["openai", "FAL", "photoroom ", None, True, 1])
def test_plan_engine_rejects_unknown_values(plan_data, value):
    plan_data["engine"] = value
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_data)


def test_plan_engine_defaults_to_local(plan_data):
    assert "engine" not in plan_data
    assert PlanRequest.model_validate(plan_data).engine == "local"
