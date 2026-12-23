"""Which gateway ``kirocrew stop`` and ``kirocrew restart`` act on without ``--port``.

Without ``--port`` both go to the installed service first. A shell that exports
``KIROCREW_PORT`` or ``KIROCREW_HOME`` (the Dev Mode shell in the getting-started
guide) names a gateway of its own, which is often not the service's: sending
that shell's stop to the service takes the main gateway down and leaves the dev
one running (#57356).

:func:`shell_targeted_port` decides from live facts, never from the service's
definition (an override file and the home's ``.env`` can both change what the
unit runs): the main pid of each running unit, the holder of the shell's
``gateway.lock`` and the listener on the shell's port. The service stays the
target only when both of those are the service's own process. A shell gateway
that is not the service's is the target, exactly as ``--port`` would make it.
Anything in between is refused before anything is signalled.
"""

from __future__ import annotations

import os
import sys

from kiro_crew import gateway_lock, platform_compat, port_resolution
from kiro_crew.config import loader
from kiro_crew.sel import sel
from kiro_crew.service import gateway_identity


def _runs_under(pid: int, service_pids: list[int]) -> bool:
    """Whether *pid* is a unit's main pid, or the child of one (a launcher that spawned it)."""
    return pid in service_pids or platform_compat.get_ppid(pid) in service_pids


def _decide(cli_port: int | None) -> "tuple[int | None, str]":
    """``(port to pass on, reason)``: ``None`` keeps the service path, a reason refuses."""
    if cli_port is not None:
        return cli_port, ""
    port, source = port_resolution.resolve_client_port_src(None)
    if source != "env" and not os.environ.get("KIROCREW_HOME", "").strip():
        return None, ""
    service_pids = gateway_identity.service_main_pids()
    if service_pids == []:
        # No running service to mistake for the shell's gateway: unchanged.
        return None, ""
    if service_pids is None:
        return None, "the service manager did not answer for every scope"
    try:
        holder = gateway_lock.lock_holder(loader.config_dir()).pid
    except gateway_lock.LockProbeError:
        return None, "this shell's gateway.lock could not be read"
    listeners, complete = platform_compat.probe_port_listeners(port)
    if not complete:
        return None, f"the listener on port {port} could not be looked up"
    named = {entry.pid for entry in listeners}
    if holder is not None and named and named != {holder}:
        return None, f"KIROCREW_HOME and port {port} name different gateways"
    if holder is not None:
        named.add(holder)
    if not named:
        # The shell's own gateway is not running, and the service's runs elsewhere.
        return port, ""
    ours = [_runs_under(pid, service_pids) for pid in named]
    if all(ours) and holder is not None:
        return None, ""
    if not any(ours):
        return port, ""
    return None, f"the gateway on port {port} is the service's, but this shell's home is not"


def shell_targeted_port(cli_port: int | None, operation: str) -> int | None:
    """The ``--port`` value *operation* (``gateway_stop`` / ``gateway_restart``) acts as if given.

    *cli_port* itself when ``--port`` was passed. ``None`` (go to the service
    first, as before) when the shell names no gateway, no service runs, or the
    gateway it names is the service's. The shell's port when it names another
    gateway. Exits 1 with one audit record, signalling nothing, when it cannot
    tell which.
    """
    port, reason = _decide(cli_port)
    if not reason:
        return port
    sel().log_api_access(
        caller="cli",
        operation=operation,
        outcome="denied",
        source="cli",
        resources="reason=environment_target_unclear",
    )
    verb = "stopped" if operation == "gateway_stop" else "restarted"
    print(
        f"❌ Nothing {verb}: this shell sets KIROCREW_PORT or KIROCREW_HOME, and it is not "
        f"clear whether they name the running kirocrew service's gateway ({reason}).\n"
        "   Pass --port to act on the gateway on that port, or unset KIROCREW_PORT and "
        "KIROCREW_HOME to act on the service."
    )
    sys.exit(1)
