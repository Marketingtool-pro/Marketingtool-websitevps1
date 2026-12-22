"""Thinking-block handling in the Personal AI Assistant.

Claude Fable 5.2 returns thinking blocks on every turn. They must be stored
exactly as returned and sent back unchanged, and nothing before them may change
between requests (the "prefix check"). These tests pin that down without
calling the real API.
"""

import copy
import json
from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from anthropic.types.beta import BetaMessage
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from wowdash_app.assistant_history import HISTORY_LIMIT, build_api_messages, serialize_content
from wowdash_app.models import AssistantConversation, AssistantMessage
from wowdash_app.views.new_features import ASSISTANT_SYSTEM_PROMPT

IST = ZoneInfo("Asia/Kolkata")

# The wire format of a Fable 5.2 turn that went through a fallback: an empty
# thinking block with only a signature, redacted thinking, a fallback marker
# and the answer. `from` is a Python keyword, which is why SDK dumps differ.
RAW_TURN_ONE = [
    {"type": "fallback", "from": {"model": "claude-fable-5-2"},
     "to": {"model": "claude-opus-4-8"}, "trigger": {"type": "refusal", "category": "cyber"}},
    {"type": "thinking", "thinking": "", "signature": "EosnCkYICxIMsig-one=="},
    {"type": "redacted_thinking", "data": "ZW5jcnlwdGVk"},
    {"type": "text", "text": "  First answer, **bold**.\n"},
]
RAW_TURN_TWO = [
    {"type": "thinking", "thinking": "", "signature": "EosnCkYICxIMsig-two=="},
    {"type": "text", "text": "Second answer."},
]


def beta_message(content, stop_reason="end_turn"):
    return BetaMessage.model_validate({
        "id": "msg_test", "type": "message", "role": "assistant",
        "model": "claude-fable-5-2", "content": copy.deepcopy(content),
        "stop_reason": stop_reason, "stop_sequence": None, "stop_details": None,
        "usage": {"input_tokens": 10, "output_tokens": 20},
    })


def stored(role, content, day, blocks=None):
    return SimpleNamespace(
        role=role, content=content, content_blocks=blocks,
        timestamp=datetime(2026, 12, day, 12, 0, tzinfo=dt_timezone.utc),
    )


class SerializeContentTests(SimpleTestCase):
    def test_round_trips_the_wire_format_exactly(self):
        message = beta_message(RAW_TURN_ONE)
        self.assertEqual(serialize_content(message.content), RAW_TURN_ONE)

    def test_result_is_json_safe(self):
        message = beta_message(RAW_TURN_ONE)
        self.assertEqual(json.loads(json.dumps(serialize_content(message.content))), RAW_TURN_ONE)

    def test_model_dump_would_have_corrupted_the_blocks(self):
        # Guards the reason serialize_content uses to_dict(): model_dump renames
        # `from` and adds `citations: null`, which is an edited block to the API.
        dumped = [block.model_dump() for block in beta_message(RAW_TURN_ONE).content]
        self.assertNotEqual(dumped, RAW_TURN_ONE)


class BuildApiMessagesTests(SimpleTestCase):
    def test_replays_assistant_blocks_unchanged(self):
        history = build_api_messages([
            stored("user", "Hi", 21),
            stored("assistant", "First answer, bold.", 21, blocks=RAW_TURN_ONE),
            stored("user", "More", 21),
        ])
        self.assertEqual(history[1], {"role": "assistant", "content": RAW_TURN_ONE})
        # The empty thinking block, redacted block and fallback marker all survive.
        self.assertEqual([b["type"] for b in history[1]["content"]],
                         ["fallback", "thinking", "redacted_thinking", "text"])

    def test_turns_saved_before_content_blocks_existed_go_back_as_text(self):
        history = build_api_messages([
            stored("user", "Hi", 21),
            stored("assistant", "Old answer", 21, blocks=None),
            stored("user", "More", 21),
        ])
        self.assertEqual(history[1], {"role": "assistant", "content": "Old answer"})

    def test_date_goes_in_the_user_turn_not_the_system_prompt(self):
        self.assertNotIn("Current date", ASSISTANT_SYSTEM_PROMPT)
        history = build_api_messages([
            stored("user", "Hi", 21),
            stored("assistant", "A", 21, blocks=RAW_TURN_TWO),
            stored("user", "Same day", 21),
            stored("assistant", "B", 21, blocks=RAW_TURN_TWO),
            stored("user", "Next day", 22),
        ])
        self.assertEqual(history[0]["content"], "[Today is 2026-12-21]\n\nHi")
        self.assertEqual(history[2]["content"], "Same day")
        self.assertEqual(history[4]["content"], "[Today is 2026-12-22]\n\nNext day")

    def test_rebuilding_gives_identical_output(self):
        messages = [
            stored("user", "Hi", 21),
            stored("assistant", "A", 21, blocks=RAW_TURN_ONE),
            stored("user", "More", 22),
        ]
        self.assertEqual(build_api_messages(messages), build_api_messages(messages))

    def test_long_conversation_slides_without_any_thinking(self):
        messages = []
        for i in range(HISTORY_LIMIT + 6):
            role = "user" if i % 2 == 0 else "assistant"
            messages.append(stored(role, f"m{i}", 21, blocks=RAW_TURN_TWO if role == "assistant" else None))
        newest = messages[-(HISTORY_LIMIT + 1):]  # what the view fetches
        history = build_api_messages(newest)
        self.assertLessEqual(len(history), HISTORY_LIMIT)
        self.assertEqual(history[0]["role"], "user")          # opens with a user turn
        self.assertTrue(history[-1]["content"].endswith(newest[-1].content))  # newest user turn last
        for turn in history:
            self.assertIsInstance(turn["content"], str)      # no thinking blocks sent

    def test_exactly_at_the_limit_still_replays_thinking(self):
        messages = []
        for i in range(HISTORY_LIMIT - 1):
            role = "user" if i % 2 == 0 else "assistant"
            messages.append(stored(role, f"m{i}", 21, blocks=RAW_TURN_TWO if role == "assistant" else None))
        messages.append(stored("user", "latest", 21))
        history = build_api_messages(messages)
        self.assertEqual(len(history), HISTORY_LIMIT)
        self.assertTrue(any(isinstance(t["content"], list) for t in history))


class AssistantChatViewTests(TestCase):
    """Drives the real view with a fake Anthropic client."""

    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_superuser("admin", "admin@example.com", "pw")
        self.client.force_login(self.user)
        patcher = mock.patch("anthropic.Anthropic")
        self.anthropic = patcher.start()
        self.addCleanup(patcher.stop)
        self.create = self.anthropic.return_value.beta.messages.create

    def send(self, text, conversation_id=None):
        body = {"message": text}
        if conversation_id:
            body["conversation_id"] = conversation_id
        response = self.client.post(
            reverse("ai_assistant_chat"), data=json.dumps(body), content_type="application/json"
        )
        if response["Content-Type"] != "application/json":
            self.fail(f"Expected JSON, got {response.status_code} -> {response.get('Location')}")
        return response.json()

    def test_stores_blocks_and_sends_them_back_with_an_append_only_prefix(self):
        self.create.side_effect = [beta_message(RAW_TURN_ONE), beta_message(RAW_TURN_TWO)]

        # Midnight (the site runs on Asia/Kolkata time) passes between the two
        # exchanges. Nothing already stored changes; only the clock moves on.
        before_midnight = datetime(2026, 12, 21, 23, 0, tzinfo=IST)
        after_midnight = datetime(2026, 12, 22, 2, 0, tzinfo=IST)
        with mock.patch("django.utils.timezone.now", return_value=before_midnight):
            first = self.send("Hello")
        self.assertTrue(first["success"], first)
        reply = AssistantMessage.objects.get(role="assistant")
        self.assertEqual(reply.content_blocks, RAW_TURN_ONE)   # stored exactly as returned
        self.assertEqual(first["message"], "First answer, **bold**.")  # page still gets plain text

        with mock.patch("django.utils.timezone.now", return_value=after_midnight):
            second = self.send("And now?", conversation_id=first["conversation_id"])
        self.assertTrue(second["success"], second)

        request_one = self.create.call_args_list[0].kwargs
        request_two = self.create.call_args_list[1].kwargs

        # The system prompt never changes, so stored thinking stays valid.
        self.assertEqual(request_one["system"], request_two["system"])
        self.assertEqual(request_one["system"], ASSISTANT_SYSTEM_PROMPT)

        # The second request is the first one, then the assistant turn exactly
        # as returned, then the new user turn: nothing before it was edited.
        sent_one = request_one["messages"]
        sent_two = request_two["messages"]
        self.assertEqual(sent_two[:len(sent_one)], sent_one)
        self.assertEqual(sent_two[len(sent_one)], {"role": "assistant", "content": RAW_TURN_ONE})
        self.assertTrue(sent_two[-1]["content"].endswith("And now?"))
        self.assertEqual(sent_one[0]["content"], "[Today is 2026-12-21]\n\nHello")
        self.assertEqual(sent_two[-1]["content"], "[Today is 2026-12-22]\n\nAnd now?")  # new day, announced at the end
        self.assertEqual(len(sent_two), len(sent_one) + 2)

        # The settings that go with thinking and fallback blocks are still sent.
        for request in (request_one, request_two):
            self.assertEqual(request["thinking"], {"type": "adaptive"})
            self.assertEqual(request["betas"], ["server-side-fallback-2026-07-01"])
            self.assertEqual(request["fallbacks"], "default")
            self.assertEqual(request["model"], "claude-fable-5-2")

    def test_conversation_survives_past_the_history_window(self):
        # Before: [:20] kept the OLDEST 20 messages, so from the 11th question
        # on the request ended on an assistant turn and the API answered 400.
        self.create.side_effect = lambda **kw: beta_message(RAW_TURN_TWO)
        conversation_id = None
        for i in range(HISTORY_LIMIT):  # 2 * HISTORY_LIMIT messages in total
            result = self.send(f"question {i}", conversation_id)
            self.assertTrue(result["success"], result)
            conversation_id = result["conversation_id"]

        last = self.create.call_args.kwargs["messages"]
        self.assertEqual(last[0]["role"], "user")
        self.assertEqual(last[-1]["role"], "user")
        self.assertTrue(last[-1]["content"].endswith(f"question {HISTORY_LIMIT - 1}"))
        self.assertLessEqual(len(last), HISTORY_LIMIT)
        self.assertTrue(all(isinstance(turn["content"], str) for turn in last))

    def test_refusal_stores_no_assistant_turn(self):
        self.create.side_effect = [beta_message([{"type": "text", "text": ""}], stop_reason="refusal")]
        result = self.send("Hello")
        self.assertFalse(result["success"])
        self.assertEqual(AssistantMessage.objects.filter(role="assistant").count(), 0)
        self.assertEqual(AssistantConversation.objects.count(), 1)
