"""Tests for mock asset placeholder URLs."""

from urllib.parse import unquote
from xml.etree import ElementTree

import pytest

from llm_rpg.assets import (
    AssetGenerationRequest,
    AssetStatus,
    AssetType,
    MockAssetProvider,
    MockPortraitGenerator,
    MockSceneGenerator,
    PortraitExpression,
    PortraitRequest,
    PortraitStyle,
    SceneRequest,
    TimeOfDay,
    WeatherCondition,
)


def assert_svg_data_uri(url: str) -> None:
    """Assert that a URL is a self-contained, parseable inline SVG data URI."""
    assert isinstance(url, str)
    assert "example.com" not in url
    assert url.startswith("data:image/svg+xml")
    header, separator, payload = url.partition(",")
    assert separator == ","
    assert header.startswith("data:image/svg+xml")
    root = ElementTree.fromstring(unquote(payload))
    assert root.tag == "{http://www.w3.org/2000/svg}svg"


@pytest.mark.asyncio
@pytest.mark.parametrize("asset_type", [AssetType.PORTRAIT, AssetType.SCENE])
async def test_mock_provider_image_assets_use_inline_svg(asset_type):
    provider = MockAssetProvider()
    request = AssetGenerationRequest(
        asset_type=asset_type,
        request_id=f"mock-{asset_type.value}-001",
    )

    result = await provider.generate(request)

    assert result.status == AssetStatus.COMPLETED
    assert result.asset_url is not None
    assert_svg_data_uri(result.asset_url)


@pytest.mark.asyncio
@pytest.mark.parametrize("asset_type", [AssetType.BGM, AssetType.SFX])
async def test_mock_provider_audio_assets_keep_legacy_urls(asset_type):
    provider = MockAssetProvider()
    request = AssetGenerationRequest(
        asset_type=asset_type,
        request_id=f"mock-{asset_type.value}-001",
    )

    result = await provider.generate(request)

    assert result.status == AssetStatus.COMPLETED
    assert result.asset_url is not None
    assert result.asset_url.startswith("https://example.com/mock/")


@pytest.mark.asyncio
async def test_mock_scene_generator_uses_inline_svg_urls():
    generator = MockSceneGenerator()
    request = SceneRequest(
        asset_type=AssetType.SCENE,
        request_id="scene-mock-001",
        location_id="loc_test",
        location_name="Test Location",
        time_of_day=TimeOfDay.DAY,
        weather=WeatherCondition.CLEAR,
    )

    result = await generator.generate_scene(request)

    assert result.image_url is not None
    assert result.thumbnail_url is not None
    assert_svg_data_uri(result.image_url)
    assert_svg_data_uri(result.thumbnail_url)


@pytest.mark.asyncio
async def test_mock_portrait_generator_uses_inline_svg_urls():
    generator = MockPortraitGenerator()
    request = PortraitRequest(
        asset_type=AssetType.PORTRAIT,
        request_id="portrait-mock-001",
        npc_id="npc_test",
        npc_name="Test NPC",
        style=PortraitStyle.ANIME,
        expression=PortraitExpression.NEUTRAL,
    )

    result = await generator.generate_portrait(request)

    assert result.image_url is not None
    assert result.thumbnail_url is not None
    assert_svg_data_uri(result.image_url)
    assert_svg_data_uri(result.thumbnail_url)

    variations = await generator.generate_variations(request, num_variations=2)
    assert len(variations) == 2
    for variation in variations:
        assert variation.image_url is not None
        assert variation.thumbnail_url is not None
        assert_svg_data_uri(variation.image_url)
        assert_svg_data_uri(variation.thumbnail_url)

    modified = await generator.modify_expression(
        base_portrait_id="portrait_base_001",
        new_expression=PortraitExpression.HAPPY,
    )
    assert modified.image_url is not None
    assert modified.thumbnail_url is not None
    assert_svg_data_uri(modified.image_url)
    assert_svg_data_uri(modified.thumbnail_url)
    assert "happy" in modified.image_url
