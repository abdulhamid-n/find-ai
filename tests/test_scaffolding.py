"""Smoke test: package imports, pytest-asyncio works."""
import pytest


def test_package_imports():
    import imposter  # noqa: F401


@pytest.mark.asyncio
async def test_async_test_harness():
    import asyncio

    await asyncio.sleep(0)
    assert True
