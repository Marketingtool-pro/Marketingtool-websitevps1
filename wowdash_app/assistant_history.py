"""Conversation history for the Personal AI Assistant (Claude Fable 5.2).

Why this exists: Claude Fable 5.2 always thinks, and every assistant turn comes
back with thinking blocks (often with empty text, but always with a signature).
Anthropic's rules for those blocks
(https://platform.claude.com/docs/en/build-with-claude/thinking) are:

* Keep the response's ``content`` exactly as returned - thinking, empty
  thinking, ``redacted_thinking`` and ``fallback`` blocks included - and send
  it back unchanged on the next turn.
* The model checks that nothing before a thinking block changed: not the
  system prompt, not an earlier message. A change makes the request fail with
  a 400 (see "Prefix checks on thinking blocks" in the docs). So history must
  be append-only: the system prompt is built once, and updates (like today's
  date) go into a new message at the end.
* Leaving thinking out of earlier turns is allowed outside a tool loop, as
  long as no thinking is kept. That is what the sliding window below does.

These helpers keep that logic in one place, away from the Django view.
"""

from django.utils import timezone

# How many of the newest messages Claude sees. While the whole conversation
# fits, the stored thinking blocks are replayed; past it, the newest messages
# are sent as plain text with no thinking, because a sliding window changes
# the messages before every block and would fail the prefix check.
HISTORY_LIMIT = 20


def serialize_content(content):
    """Return ``response.content`` as JSON-safe dicts, exactly as the API sent it.

    ``to_dict()`` keeps the wire format (``from`` stays ``from``, unset fields
    stay out). ``model_dump()`` would rename and add fields, and the API
    rejects a thinking run that was edited.
    """
    return [block.to_dict(mode="json") for block in content]


def _local_day(timestamp):
    if timezone.is_aware(timestamp):
        timestamp = timezone.localtime(timestamp)
    return timestamp.date()


def _with_date_note(text, timestamp, previous_day):
    """Put the date in the user turn when the day changes (and on the first turn).

    The system prompt can't carry the date: it would change at midnight and
    invalidate the thinking stored before it. The note is derived from the
    message's own timestamp, so rebuilding the history gives the same bytes
    every time.
    """
    day = _local_day(timestamp)
    if day != previous_day:
        text = f"[Today is {day:%Y-%m-%d}]\n\n{text}"
    return text, day


def build_api_messages(newest_messages, limit=HISTORY_LIMIT):
    """Build the ``messages`` list for the Messages API.

    ``newest_messages`` is up to ``limit + 1`` stored messages, oldest first,
    ending with the user message that was just saved. Passing one more than
    the limit is how the caller says "there are more than ``limit``".
    """
    stored = list(newest_messages)
    replay_thinking = len(stored) <= limit
    window = stored[-limit:]
    # A conversation has to open with a user turn.
    while window and window[0].role != "user":
        window.pop(0)

    messages = []
    previous_day = None
    for message in window:
        if message.role == "user":
            text, previous_day = _with_date_note(message.content, message.timestamp, previous_day)
            messages.append({"role": "user", "content": text})
            continue
        # Only a whole conversation replays thinking. Older turns saved before
        # content_blocks existed have no blocks and go back as text.
        blocks = message.content_blocks if replay_thinking else None
        messages.append({"role": "assistant", "content": blocks or message.content})
    return messages
