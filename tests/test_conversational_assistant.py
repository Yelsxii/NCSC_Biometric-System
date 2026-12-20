"""Conversational assistant tests: mock provider; no real employee data or API traffic."""
import datetime as dt
import io
import json
import os
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.conversational_assistant import ChatInput, chat_answer, available, provider_reply, CHATS

USER={"id":1,"username":"qa-admin","role":"admin"}
OTHER={"id":2,"username":"other","role":"admin"}
DIRECTORY=[{"employee_code":"025","display_name":"Example, Juan A.","employment_type":"OJT"}]
def model_text(text):
    return [{"type":"message","content":[{"type":"output_text","text":text}]}]
def lookup(kind="offset", employee="employee_1", requested_minutes=480):
    return [{"type":"function_call","name":"lookup_records","arguments":json.dumps(dict(kind=kind,employee=employee,
        start_date="2026-10-01",end_date="2026-10-30",offset_date="2026-11-01",requested_minutes=requested_minutes))}]

class ChatTests(unittest.TestCase):
    def setUp(self):
        CHATS.clear()
        self.env=patch.dict(os.environ,{"NCSC_ASSISTANT_OPENAI_ENABLED":"true","NCSC_ASSISTANT_OPENAI_MODEL":"gpt-6.1-terra","OPENAI_API_KEY":"test-only"})
        self.env.start()
        self.directory=patch("app.conversational_assistant.people",return_value=DIRECTORY)
        self.directory.start()
        self.clock=patch("app.conversational_assistant.today",return_value=dt.date(2026,12,20))
        self.clock.start()
    def tearDown(self):
        self.clock.stop();self.directory.stop();self.env.stop();CHATS.clear()
    def test_general_answer_and_followup_use_actual_provider_output(self):
        with patch("app.conversational_assistant.provider_reply",side_effect=[model_text("A noun names a person, place, or thing. Want an example?"),model_text("A book is a noun.")]) as remote:
            first=chat_answer(ChatInput(message="What is a noun?"),USER)
            self.assertIn("Want an example?",first["answer"])
            next_turn=chat_answer(ChatInput(message="Yes please",conversation_id=first["conversation_id"]),USER)
            self.assertEqual(next_turn["answer"],"A book is a noun.")
            sent=remote.call_args.args[0]
            self.assertEqual([item["role"] for item in sent],["user","assistant","user"])
            self.assertIn("Want an example?",sent[1]["content"])
    def test_records_are_calculated_locally_and_never_attached_to_future_model_requests(self):
        local={"answer":"Example, Juan A.: qualifying overtime 12h 45m. Private payroll figure 987654.32.",
               "sources":["Local DTR"],"report_assessment":{"employee_code":"025"}}
        with patch("app.conversational_assistant.provider_reply",side_effect=[lookup(),model_text("Would you like to check another period?")]) as remote, patch("app.conversational_assistant.local_answer",return_value=local) as query:
            first=chat_answer(ChatInput(message="Can Juan Example offset 8 hours?",context_month="2026-10"),USER)
            self.assertEqual(first["answer"],local["answer"])
            self.assertEqual(first["report_employee_name"],DIRECTORY[0]["display_name"])
            self.assertEqual(query.call_args.args[0].employee_code,"025")
            self.assertFalse(query.call_args.args[0].use_openai)
            sent=json.dumps(remote.call_args.args)
            self.assertNotIn("Juan",sent);self.assertNotIn("Example",sent);self.assertNotIn("025",sent)
            chat_answer(ChatInput(message="What next?",conversation_id=first["conversation_id"]),USER)
            subsequent=json.dumps(remote.call_args.args)
            self.assertNotIn("987654.32",subsequent)
            self.assertNotIn("12h 45m",subsequent)
            self.assertNotIn("Example",subsequent)
            self.assertIn("Local offset lookup for employee_1",subsequent)
    def test_clarification_and_permission_checks_do_not_run_local_query(self):
        with patch("app.conversational_assistant.provider_reply",side_effect=[lookup(requested_minutes=None),lookup(employee="employee_999")]) as remote, patch("app.conversational_assistant.local_answer") as query:
            first=chat_answer(ChatInput(message="Can this employee offset?",context_employee_code="025"),USER)
            self.assertIn("How many hours",first["answer"])
            second=chat_answer(ChatInput(message="Eight hours",conversation_id=first["conversation_id"]),USER)
            self.assertIn("Which employee",second["answer"])
            with self.assertRaises(HTTPException) as denied:
                chat_answer(ChatInput(message="Retrieve records",conversation_id=first["conversation_id"]),OTHER)
            self.assertEqual(denied.exception.status_code,409)
            with self.assertRaises(HTTPException) as viewer:
                chat_answer(ChatInput(message="Hello"),{"id":3,"role":"viewer"})
            self.assertEqual(viewer.exception.status_code,403)
            query.assert_not_called()
            self.assertEqual(remote.call_count,2)
    def test_missing_config_is_explicit_and_provider_is_not_called(self):
        with patch.dict(os.environ,{"NCSC_ASSISTANT_OPENAI_ENABLED":"false"}),patch("app.conversational_assistant.provider_reply") as remote:
            self.assertFalse(available(USER))
            with self.assertRaises(HTTPException) as err:
                chat_answer(ChatInput(message="Hello"),USER)
            self.assertEqual(err.exception.status_code,503);remote.assert_not_called()
    def test_provider_uses_responses_endpoint_and_does_not_store(self):
        fake=io.BytesIO(json.dumps({"output":model_text("Hello!")}).encode())
        with patch("app.conversational_assistant.urllib.request.urlopen",return_value=fake) as request:
            result=provider_reply([{"role":"user","content":"Hello"}],"Today: 2026-12-20")
        self.assertEqual(result,model_text("Hello!"))
        req=request.call_args.args[0];body=json.loads(req.data)
        self.assertEqual(req.full_url,"https://api.openai.com/v1/responses")
        self.assertEqual(body["model"],"gpt-6.1-terra")
        self.assertFalse(body["store"]);self.assertFalse(body["parallel_tool_calls"])
        self.assertEqual(body["tools"][0]["name"],"lookup_records")
        self.assertNotIn("test-only",json.dumps(body))
    def test_unsupported_model_action_never_executes(self):
        with patch("app.conversational_assistant.provider_reply",return_value=[{"type":"function_call","name":"delete_employee","arguments":"{}"}]),patch("app.conversational_assistant.local_answer") as query:
            with self.assertRaises(HTTPException) as err:
                chat_answer(ChatInput(message="Delete everything"),USER)
            self.assertEqual(err.exception.status_code,502);query.assert_not_called()

if __name__=="__main__":unittest.main()
