"""API schemas of the geo app that other apps embed."""

from ninja import Field, Schema


class BasemapArchiveOut(Schema):
    name: str
    minzoom: int
    maxzoom: int
    bounds: list[float] = Field(description="west, south, east, north in degrees")
    bytes: int


class BasemapOut(Schema):
    """The self-hosted basemap files the map can use (item 46c, D-480; docs/basemap.md). Sent
    inside `GET /me` only when it is on and complete, so the map picks its style before it is
    first drawn (and never asks a third party for a viewport it can draw itself)."""

    base: str = Field(description="path prefix of the archives, glyphs and sprites (same origin)")
    fallback: str = Field(description='"hosted": OpenFreeMap outside the extract; "none": never')
    build: str = Field(description="the Protomaps build the archives were cut from, or empty")
    region: BasemapArchiveOut | None
    world: BasemapArchiveOut | None
