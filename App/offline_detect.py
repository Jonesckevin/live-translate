"""Outbound-network detection for OFFLINE_MODE=auto.

A single refused probe proves nothing: many networks and Docker hosts block or
hijack TCP/53 to 8.8.8.8, which used to report a working connection as offline
and push the UI onto server-side Whisper for speech-to-text. Any successful
probe therefore means "online".
"""

import os
import socket
import time

PROBE_TTL = 30.0      # seconds between network probes
PROBE_TIMEOUT = 1.5   # seconds per target
PROBE_BUDGET = 3.0    # seconds for the whole probe
PROBE_TARGETS = (
    ('1.1.1.1', 443),
    ('8.8.8.8', 443),
    ('9.9.9.9', 443),
)
_TRUE_VALUES = {'1', 'true', 'yes', 'on', 'offline'}
_FALSE_VALUES = {'0', 'false', 'no', 'off', 'online'}

_probe_cache = {'result': None, 'ts': 0.0}


def probe_online(total_budget=PROBE_BUDGET):
    """True if any outbound probe connects; refusing one target proves nothing."""
    deadline = time.monotonic() + total_budget
    for host, port in PROBE_TARGETS:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            with socket.create_connection(
                (host, port), timeout=min(PROBE_TIMEOUT, remaining)
            ):
                return True
        except OSError:
            continue
    return False


def reset_cache():
    """Clear the cached probe result."""
    _probe_cache.update(result=None, ts=0.0)


def is_offline_mode():
    """Detect if app should run in offline mode."""
    env_offline = os.environ.get('OFFLINE_MODE', 'auto').strip().lower()
    if env_offline in _TRUE_VALUES:
        return True
    if env_offline in _FALSE_VALUES:
        return False

    now = time.time()
    if _probe_cache['result'] is not None and (now - _probe_cache['ts']) < PROBE_TTL:
        return _probe_cache['result']

    result = not probe_online()
    _probe_cache['result'] = result
    _probe_cache['ts'] = now
    return result
