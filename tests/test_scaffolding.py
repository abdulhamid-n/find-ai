"""Smoke test: package imports, pytest-asyncio works."""
import asyncio

import pytest


def test_package_imports():
    import imposter  # noqa: F401


async def test_async_test_harness():
    await asyncio.sleep(0)
    assert True
