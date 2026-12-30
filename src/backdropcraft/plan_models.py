"""Strict request contracts for scanning and material plans (no execution)."""

from __future__ import annotations

import os
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .materials import validate_relative_path


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


PathString = Annotated[str, Field(min_length=1, max_length=4096)]
Identifier = Annotated[str, Field(min_length=1, max_length=256)]


class ScanRequest(StrictModel):
    input_root: PathString
    product_mode: bool = False
    auto_number: bool = True
    start_number: Annotated[int, Field(ge=1, le=999999)] = 1


class SingleSource(StrictModel):
    kind: Literal["single"]
    upload_id: Identifier


class FolderSource(StrictModel):
    kind: Literal["folder"]
    scan_id: Identifier


Source = Annotated[SingleSource | FolderSource, Field(discriminator="kind")]


class SolidBackground(StrictModel):
    kind: Literal["solid"]
    color: Annotated[str, Field(min_length=7, max_length=7, pattern=r"^#[0-9A-Fa-f]{6}$")]


class ImageBackground(StrictModel):
    kind: Literal["image"]
    asset_id: Identifier


Background = Annotated[SolidBackground | ImageBackground, Field(discriminator="kind")]


class AssetReference(StrictModel):
    asset_id: Identifier


class GlobalMaterials(StrictModel):
    background: Background
    logo: AssetReference | None
    watermark: AssetReference | None


class InheritOverride(StrictModel):
    mode: Literal["inherit"]


class NoneOverride(StrictModel):
    mode: Literal["none"]


class BackgroundSetOverride(StrictModel):
    mode: Literal["set"]
    value: Background


class OverlaySetOverride(StrictModel):
    mode: Literal["set"]
    value: AssetReference


BackgroundOverride = Annotated[InheritOverride | BackgroundSetOverride, Field(discriminator="mode")]
OverlayOverride = Annotated[
    InheritOverride | OverlaySetOverride | NoneOverride, Field(discriminator="mode")
]


class DirectoryOverride(StrictModel):
    relative_path: PathString
    background: BackgroundOverride = Field(default_factory=lambda: InheritOverride(mode="inherit"))
    logo: OverlayOverride = Field(default_factory=lambda: InheritOverride(mode="inherit"))
    watermark: OverlayOverride = Field(default_factory=lambda: InheritOverride(mode="inherit"))

    @field_validator("relative_path")
    @classmethod
    def child_directory(cls, value: str) -> str:
        value = validate_relative_path(value)
        if value == ".":
            raise ValueError("根目录不能覆盖，请修改 globals。")
        return value


class PlanRequest(StrictModel):
    source: Source
    output_root: PathString
    product_mode: bool = False
    products: Annotated[list[PathString], Field(max_length=2000)] | None = None
    repair_path: PathString | None = None
    material_mode: Literal["uniform", "per_directory"]
    globals: GlobalMaterials
    overrides: Annotated[list[DirectoryOverride], Field(max_length=9999)]
    ratio: Literal["original", "1:1", "4:3"]
    brightness: Annotated[int, Field(ge=50, le=200)] = 100
    engine: Literal["local", "tencent", "volcengine", "fal", "photoroom"] = "local"
    output_format: Literal["png"]
    skip_policy: Literal["never"]
    expected_capabilities_revision: Annotated[int, Field(gt=0)]

    @model_validator(mode="after")
    def coherent_material_rules(self) -> Self:
        if self.product_mode:
            if self.source.kind != "folder" or not self.products:
                raise ValueError("请选择需要处理的产品。")
            for product in self.products:
                validate_relative_path(product)
            if self.repair_path:
                validate_relative_path(self.repair_path)
        elif self.products is not None or self.repair_path is not None:
            raise ValueError("仅产品模式支持选择产品。")
        if self.source.kind == "single" and self.material_mode != "uniform":
            raise ValueError("single 只能使用 uniform。")
        if self.material_mode == "uniform" and self.overrides:
            raise ValueError("uniform 不能包含目录覆盖。")
        seen: set[str] = set()
        for override in self.overrides:
            key = os.path.normcase(override.relative_path)
            if key in seen:
                raise ValueError("目录覆盖不能重复或按文件系统大小写语义重名。")
            seen.add(key)
        return self
