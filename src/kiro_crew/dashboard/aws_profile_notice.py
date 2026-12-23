"""The chat notice for an OpenCode session whose Bedrock provider names an AWS profile.

OpenCode's credential mask hides ``~/.aws``, so that profile cannot load and every
Bedrock call signed with it fails. The provider words the warning from the
spawn's config read-back (``LLMProvider.hidden_aws_profile_notice``); this module shows
it once, on a new session, before the first prompt goes out.

Like the sibling ``harness_project_config_notice``, the text is redacted through
``agent_welcome._display_text`` before it reaches ``append_and_surface`` (the transcript
broadcast is the registered sink), so no chat-runner composition is needed.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def surface_hidden_aws_profile(state: Any, slot: Any, provider: Any) -> None:
    """One warning row when *provider*'s session names an AWS profile it cannot load.

    Best-effort and in memory: a failed read renders nothing rather than failing the turn.
    """
    from kiro_crew.dashboard.agent_welcome import _display_text as redact
    from kiro_crew.dashboard.session_notice_marks import _session_notice_is_new
    from kiro_crew.dashboard.state import append_and_surface

    try:
        text = provider.hidden_aws_profile_notice()
    except Exception:  # noqa: BLE001 - a notice must never fail a turn
        logger.debug("could not read the session's AWS profile notice", exc_info=True)
        return
    if not isinstance(text, str) or not text:
        return
    text = redact(text)
    if _session_notice_is_new(slot, text):
        append_and_surface(state, slot, "notice", text, "msg msg-warn")
