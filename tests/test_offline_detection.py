"""Offline auto-detection must not treat one refused probe as "offline"."""

from __future__ import annotations

import os
import sys
from contextlib import nullcontext

import pytest

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App")
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import offline_detect  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_probe_cache(monkeypatch):
    monkeypatch.setenv("OFFLINE_MODE", "auto")
    offline_detect.reset_cache()
    yield
    offline_detect.reset_cache()


def _refuse(*_args, **_kwargs):
    raise PermissionError(13, "Permission denied")


def _never_probe(*_args, **_kwargs):
    pytest.fail("explicit OFFLINE_MODE must not probe the network")


@pytest.mark.parametrize("value", ["online", "false", "0", "no", "off"])
def test_explicit_online_skips_probe(monkeypatch, value):
    monkeypatch.setenv("OFFLINE_MODE", value)
    monkeypatch.setattr(offline_detect.socket, "create_connection", _never_probe)
    assert offline_detect.is_offline_mode() is False


@pytest.mark.parametrize("value", ["offline", "true", "1", "yes", "on"])
def test_explicit_offline_skips_probe(monkeypatch, value):
    monkeypatch.setenv("OFFLINE_MODE", value)
    monkeypatch.setattr(offline_detect.socket, "create_connection", _never_probe)
    assert offline_detect.is_offline_mode() is True


def test_auto_is_online_when_a_later_probe_connects(monkeypatch):
    # Regression: TCP/53 to 8.8.8.8 is refused on many networks even though the
    # host is online, so one refusal must not decide the result.
    attempts = []

    def fake_create_connection(address, timeout=None):
        attempts.append((address, timeout))
        if len(attempts) == 1:
            raise PermissionError(13, "Permission denied")
        return nullcontext()

    monkeypatch.setattr(offline_detect.socket, "create_connection", fake_create_connection)
    assert offline_detect.is_offline_mode() is False
    assert len(attempts) == 2


def test_auto_is_offline_when_every_probe_fails(monkeypatch):
    monkeypatch.setattr(offline_detect.socket, "create_connection", _refuse)
    assert offline_detect.is_offline_mode() is True


def test_auto_result_is_cached(monkeypatch):
    calls = []

    def fake_create_connection(address, timeout=None):
        calls.append(address)
        return nullcontext()

    monkeypatch.setattr(offline_detect.socket, "create_connection", fake_create_connection)
    assert offline_detect.is_offline_mode() is False
    assert offline_detect.is_offline_mode() is False
    assert len(calls) == 1
