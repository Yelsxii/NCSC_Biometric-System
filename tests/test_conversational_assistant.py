"""ARIA tests: simulated Ollama responses, fictional records; no external API traffic."""
import datetime as dt
import io
import json
import os
import unittest
import tempfile
from contextlib import closing
from app.db import initialize, connect
import urllib.error
from unittest.mock import patch
from fastapi import HTTPException
from app.conversational_assistant import ChatInput, chat_answer, available, provider_reply, status, MODEL_SLOT, CHATS, _recent_history, MAX_HISTORY_CHARS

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
        self.env=patch.dict(os.environ,{"NCSC_ASSISTANT_OLLAMA_ENABLED":"true","NCSC_ASSISTANT_OLLAMA_MODEL":"qwen3:1.7b","NCSC_ASSISTANT_OPENAI_ENABLED":"true","NCSC_ASSISTANT_OPENAI_MODEL":"gpt-6.1-terra","OPENAI_API_KEY":"test-only"})
        self.env.start()
        self.temp=tempfile.TemporaryDirectory()
        self.db_env=patch.dict(os.environ,{"DATABASE_PATH":self.temp.name+"/aria.sqlite3"});self.db_env.start()
        initialize()
        with closing(connect()) as con,con:
            con.executemany("INSERT INTO users(id,username,password_hash,role) VALUES(?,?,?,?)",[(1,"qa-admin","test","admin"),(2,"other","test","admin")])
        self.directory=patch("app.conversational_assistant.people",return_value=DIRECTORY)
        self.directory.start()
        self.clock=patch("app.conversational_assistant.today",return_value=dt.date(2026,12,20))
        self.clock.start()
    def tearDown(self):
        self.clock.stop();self.directory.stop();self.db_env.stop();self.env.stop();CHATS.clear();self.temp.cleanup()
    def test_saved_chat_survives_memory_eviction_and_is_private(self):
        from app.conversational_assistant import conversation_transcript
        first=chat_answer(ChatInput(message="Hi ARIA"),USER)
        token=first["conversation_id"]
        CHATS.clear()
        with patch("app.conversational_assistant.provider_reply",return_value=model_text("Yes, I remember.")) as model:
            second=chat_answer(ChatInput(message="Do you remember?",conversation_id=token),USER)
            self.assertEqual(token,second["conversation_id"])
            self.assertIn("Hello!",model.call_args.args[0][1]["content"])
        self.assertEqual(len(conversation_transcript(token,USER)["messages"]),4)
        with self.assertRaises(HTTPException) as err:
            conversation_transcript(token,OTHER)
        self.assertEqual(err.exception.status_code,404)

    def test_general_custom_query_uses_fallback_planner(self):
        plan={"dataset":"travel","employee":"all","operation":"count","filters":[{"field":"destination","op":"contains","value":"Baguio"}]}
        with patch("app.conversational_assistant.provider_reply",return_value=model_text("I cannot access records.")),patch("app.conversational_assistant._plan_record_query",return_value=plan),patch("app.conversational_assistant.execute_query",return_value={"answer":"Verified 3","sources":["Travel Orders"]}) as execute:
            response=chat_answer(ChatInput(message="How many travel orders were filed for Baguio this month?"),USER)
            self.assertEqual(response["answer"],"Verified 3")
            self.assertEqual(execute.call_args.args[0].dataset,"travel")
            self.assertTrue(response["record_lookup"])

    def test_capabilities_are_answered_without_model(self):
        with patch("app.conversational_assistant.provider_reply") as model:
            response=chat_answer(ChatInput(message="What questions can you answer regarding this system?"),USER)
            self.assertIn("Payroll",response["answer"])
            self.assertIn("Biometrics",response["answer"])
            model.assert_not_called()

    def test_simple_greeting_and_introduction_skip_model_and_directory_but_keep_history(self):
        with patch("app.conversational_assistant.provider_reply") as remote, patch("app.conversational_assistant.people") as directory:
            first=chat_answer(ChatInput(message="Hello, ARIA! Introduce yourself."),USER)
            self.assertIn("Administrative Records and Intelligence Assistant",first["answer"])
            token=first["conversation_id"]
            second=chat_answer(ChatInput(message="Hi ARIA",conversation_id=token),USER)
            self.assertEqual(second["conversation_id"],token)
            self.assertEqual(len(CHATS[token].history),4)
            remote.assert_not_called();directory.assert_not_called()
        with patch("app.conversational_assistant.provider_reply",return_value=model_text("A model answer.")) as remote:
            chat_answer(ChatInput(message="Hello ARIA, explain a noun",conversation_id=token),USER)
            remote.assert_called_once()
            self.assertIn("Hello! I’m ARIA.",remote.call_args.args[0][-2]["content"])

    def test_named_overtime_total_with_month_day_to_today_bypasses_model(self):
        """Regression for the reported ARIA failure; fictional employee/records."""
        directory=[{"employee_code":"025","display_name":"Example, Juan A.","employment_type":"COS"}]
        result={"employee":directory[0],"start_date":"2026-10-01","end_date":"2026-12-20",
                "total_seconds":180485,"counted_days":21,"overtime_days":12,"held_dates":["2026-10-03"]}
        with patch("app.conversational_assistant.people",return_value=directory), \
             patch("app.conversational_assistant.provider_reply") as model, \
             patch("app.conversational_assistant.overtime_summary",return_value=result) as summary:
            first=chat_answer(ChatInput(message="how many overtime hours that example already have accumulated from october 1 to today"),USER)
            summary.assert_called_once_with("025",dt.date(2026,10,1),dt.date(2026,12,20))
            model.assert_not_called()
            self.assertIn("50h 08m 05s",first["answer"])
            self.assertIn("December 20, 2026",first["answer"])
            self.assertTrue(first["record_lookup"])
            self.assertEqual(first["sources"],["Employee Attendance • Overtime earned"])
            self.assertIn("not an approved offset balance",first["answer"])
            self.assertIn("employee_1",CHATS[first["conversation_id"]].history[-1]["content"])

    def test_followup_new_employee_recalculates_same_period_after_restart(self):
        other={"employee_code":"026","display_name":"Second, Maria B.","employment_type":"COS"}
        directory=[*DIRECTORY,other]
        def total(code,start,end):
            return {"employee":next(p for p in directory if p["employee_code"]==code),
                    "start_date":start.isoformat(),"end_date":end.isoformat(),"total_seconds":(7200 if code=="025" else 4500),
                    "counted_days":1,"overtime_days":1,"held_dates":[]}
        with patch("app.conversational_assistant.people",return_value=directory),patch("app.conversational_assistant.provider_reply") as model,patch("app.conversational_assistant.overtime_summary",side_effect=total) as read:
            first=chat_answer(ChatInput(message="How many overtime hours has Juan Example accumulated from October 1 to today?"),USER)
            self.assertIn("2h 00m",first["answer"])
            CHATS.clear()
            second=chat_answer(ChatInput(message="How about Second?",conversation_id=first["conversation_id"]),USER)
            self.assertIn("Second, Maria B.",second["answer"])
            self.assertIn("1h 15m",second["answer"])
            self.assertNotIn("2h 00m",second["answer"])
            self.assertIn("October 1, 2026 – December 20, 2026",second["answer"])
            self.assertNotIn("Local",second["answer"])
            read.assert_called_with("026",dt.date(2026,10,1),dt.date(2026,12,20))
            new_period=chat_answer(ChatInput(message="How about last month?",conversation_id=first["conversation_id"]),USER)
            self.assertIn("November 1, 2026 – November 30, 2026",new_period["answer"])
            read.assert_called_with("026",dt.date(2026,11,1),dt.date(2026,11,30))
            model.assert_not_called()

    def test_reported_typo_period_correction_cos_and_complete_followup(self):
        casilla={"employee_code":"025","display_name":"Test Casilla","employment_type":"OJT"}
        gomez={"employee_code":"026","display_name":"Test Gomez","employment_type":"OJT"}
        cos={"employee_code":"027","display_name":"Test Contractor","employment_type":"COS"}
        directory=[casilla,gomez,cos]
        def total(code,start,end,include_days=False):
            # Fictional values; every day contributes to the calculation.
            days=[{"date":(start+dt.timedelta(days=i)).isoformat(),"seconds":60,"status":"Recorded"} for i in range((end-start).days+1)]
            return {"employee":next(p for p in directory if p["employee_code"]==code),"start_date":start.isoformat(),"end_date":end.isoformat(),"total_seconds":60*len(days),"counted_days":len(days),"overtime_days":len(days),"held_dates":[],**({"days":days} if include_days else {})}
        with patch("app.conversational_assistant.people",return_value=directory),patch("app.conversational_assistant.provider_reply") as model,patch("app.conversational_assistant.overtime_summary",side_effect=total) as read,patch("app.conversational_assistant.execute_query",return_value={"answer":"Test Contractor","sources":["Employees"]}) as catalog:
            first=chat_answer(ChatInput(message="pls look if how many ovetime does casilla have from start to beginning."),USER)
            self.assertIn("specify the overtime period",first["answer"])
            read.assert_not_called()
            token=first["conversation_id"]
            second=chat_answer(ChatInput(message="i mean from november to december",conversation_id=token),USER)
            self.assertIn("November 1, 2026 – December 20, 2026",second["answer"])
            self.assertIn("0h 50m",second["answer"])
            read.assert_called_with("025",dt.date(2026,11,1),dt.date(2026,12,20))
            employees=chat_answer(ChatInput(message="who are COS here",conversation_id=token),USER)
            self.assertEqual(employees["answer"],"Test Contractor")
            spec=catalog.call_args.args[0]
            self.assertEqual(spec.dataset,"directory")
            self.assertEqual(spec.filters[0].value,"COS")
            self.assertIsNone(spec.limit)
            third=chat_answer(ChatInput(message="pls look if how many ovetime does casilla have from november 17 until december 16",conversation_id=token),USER)
            self.assertIn("0h 30m",third["answer"])
            self.assertNotIn("Showing",third["answer"])
            fourth=chat_answer(ChatInput(message="how about gomes show us complete from nov 17 to december 15",conversation_id=token),USER)
            self.assertIn("Test Gomez",fourth["answer"])
            self.assertIn("December 15, 2026",fourth["answer"])
            self.assertNotIn("December 16, 2026",fourth["answer"])
            self.assertIn("All **29 dates**",fourth["answer"])
            self.assertEqual(sum(line.startswith("| ") for line in fourth["answer"].splitlines()),31)
            read.assert_called_with("026",dt.date(2026,11,17),dt.date(2026,12,15),include_days=True)
            model.assert_not_called()

    def test_complete_unknown_name_keeps_requested_dates_until_clarified(self):
        other={"employee_code":"026","display_name":"Test Gomez","employment_type":"OJT"}
        directory=[*DIRECTORY,other]
        def total(code,start,end,include_days=False):
            return {"employee":next(p for p in directory if p["employee_code"]==code),"start_date":start.isoformat(),"end_date":end.isoformat(),"total_seconds":60,"counted_days":1,"overtime_days":1,"held_dates":[]}
        with patch("app.conversational_assistant.people",return_value=directory),patch("app.conversational_assistant.provider_reply") as model,patch("app.conversational_assistant.overtime_summary",side_effect=total) as read:
            first=chat_answer(ChatInput(message="how many overtime hours did Example earn from November 17 to December 16"),USER)
            token=first["conversation_id"]
            clarify=chat_answer(ChatInput(message="how about unknown show us complete from nov 17 to december 15",conversation_id=token),USER)
            self.assertIn("Which employee",clarify["answer"])
            self.assertEqual(read.call_count,1)
            second=chat_answer(ChatInput(message="Gomez",conversation_id=token),USER)
            self.assertIn("December 15, 2026",second["answer"])
            read.assert_called_with("026",dt.date(2026,11,17),dt.date(2026,12,15),include_days=True)
            model.assert_not_called()

    def test_existing_saved_context_recovers_query_without_exposing_logs(self):
        from app.conversational_assistant import Conversation,_save_chat,conversation_transcript
        other={"employee_code":"026","display_name":"Second, Maria B.","employment_type":"COS"}
        directory=[*DIRECTORY,other]
        token="a"*32
        raw="Local overtime lookup for employee_1, 2026-10-01 to 2026-12-20, requested minutes None, proposed offset date None. Verified result displayed to the user.\nVerified local result: employee_1: 2h 00m."
        chat=Conversation((USER["id"],USER["username"],USER["role"]),history=[{"role":"user","content":"overtime employee_1"},{"role":"assistant","content":raw}],people={"employee_1":DIRECTORY[0]},transcript=[{"role":"user","content":"overtime Example"},{"role":"assistant","content":"Example: 2h 00m.","sources":["DTR"]}])
        _save_chat(token,chat)
        with patch("app.conversational_assistant.people",return_value=directory),patch("app.conversational_assistant.provider_reply") as model,patch("app.conversational_assistant.overtime_summary",return_value={"employee":other,"start_date":"2026-10-01","end_date":"2026-12-20","total_seconds":4500,"counted_days":1,"overtime_days":1,"held_dates":[]}) as read:
            result=chat_answer(ChatInput(message="How about Second?",conversation_id=token),USER)
            self.assertIn("1h 15m",result["answer"])
            self.assertNotIn("Verified local result",result["answer"])
            read.assert_called_once_with("026",dt.date(2026,10,1),dt.date(2026,12,20))
            model.assert_not_called()
        transcript=conversation_transcript(token,USER)
        self.assertNotIn("record_plan",json.dumps(transcript))

    def test_model_cannot_reuse_previous_employee_for_explicit_new_name(self):
        other={"employee_code":"026","display_name":"Second, Maria B.","employment_type":"COS"}
        result={"employee":other,"start_date":"2026-10-01","end_date":"2026-10-30","total_seconds":4500,"counted_days":1,"overtime_days":1,"held_dates":[]}
        with patch("app.conversational_assistant.people",return_value=[*DIRECTORY,other]),patch("app.conversational_assistant.provider_reply",return_value=lookup(kind="overtime",employee="employee_1",requested_minutes=None)),patch("app.conversational_assistant.overtime_summary",return_value=result) as read:
            first=chat_answer(ChatInput(message="Hi ARIA"),USER)
            # Reserve employee_1 for Example, so the model's deliberately stale selection differs.
            from app.conversational_assistant import _employee_token
            _employee_token(CHATS[first["conversation_id"]],DIRECTORY[0])
            reply=chat_answer(ChatInput(message="Show extra working time of Second",conversation_id=first["conversation_id"]),USER)
            read.assert_called_once_with("026",dt.date(2026,10,1),dt.date(2026,10,30))
            self.assertIn("1h 15m",reply["answer"])

    def test_model_output_does_not_show_old_technical_bookkeeping(self):
        with patch("app.conversational_assistant.provider_reply",return_value=model_text("Local overtime lookup for employee_1, 2026-10-01 to 2026-12-20, requested minutes None, proposed offset date None. Verified result displayed to the user.\nVerified local result: Here is a concise explanation.")):
            reply=chat_answer(ChatInput(message="Explain formatting."),USER)
            self.assertEqual(reply["answer"],"Here is a concise explanation.")

    def test_overtime_direct_route_clarifies_ambiguous_or_unparseable_dates(self):
        directory=[*DIRECTORY,{"employee_code":"026","display_name":"Example, Maria B.","employment_type":"COS"}]
        with patch("app.conversational_assistant.people",return_value=directory), \
             patch("app.conversational_assistant.provider_reply") as model, \
             patch("app.conversational_assistant.overtime_summary") as summary:
            reply=chat_answer(ChatInput(message="How many overtime hours did Example earn from October 1 to today?"),USER)
            self.assertIn("one employee",reply["answer"])
            reply=chat_answer(ChatInput(message="How many overtime hours did Juan Example earn from 10/1 to today?"),USER)
            self.assertIn("specify the overtime period",reply["answer"])
            summary.assert_not_called();model.assert_not_called()

    def test_model_overtime_tool_is_distinct_from_offset_assessment(self):
        result={"employee":DIRECTORY[0],"start_date":"2026-10-01","end_date":"2026-10-30",
                "total_seconds":7200,"counted_days":1,"overtime_days":1,"held_dates":[]}
        with patch("app.conversational_assistant.provider_reply",return_value=lookup(kind="overtime",requested_minutes=None)) as model, \
             patch("app.conversational_assistant.overtime_summary",return_value=result) as summary, \
             patch("app.conversational_assistant.local_answer") as other:
            reply=chat_answer(ChatInput(message="Show Juan Example's extra working time."),USER)
            self.assertIn("2h 00m",reply["answer"])
            summary.assert_called_once();other.assert_not_called();model.assert_called_once()

    def test_overtime_period_parses_common_periods_and_rejects_unclear_ranges(self):
        from app.conversational_assistant import _overtime_period
        self.assertEqual(_overtime_period("from october 1 to today",None),(dt.date(2026,10,1),dt.date(2026,12,20)))
        self.assertEqual(_overtime_period("since 2026-10-01",None),(dt.date(2026,10,1),dt.date(2026,12,20)))
        self.assertEqual(_overtime_period("last month",None),(dt.date(2026,11,1),dt.date(2026,11,30)))
        self.assertEqual(_overtime_period("october 2026",None),(dt.date(2026,10,1),dt.date(2026,10,31)))
        self.assertEqual(_overtime_period("from October 1 to December 19, 2026",None),(dt.date(2026,10,1),dt.date(2026,12,19)))
        self.assertIsNone(_overtime_period("from 10/1 to today",None))
        self.assertIsNone(_overtime_period("from October 99 to today",None))
        self.assertIsNone(_overtime_period("from December 21 to today",None))
        self.assertEqual(_overtime_period("from December 31, 2025 to January 2",None),(dt.date(2025,12,31),dt.date(2026,1,2)))

    def test_dtr_overtime_summary_uses_resolved_numeric_seconds_and_excludes_unverified(self):
        from app.attendance_insights import overtime_summary
        def row(date,seconds,complete=True,conflicts=False,future=False,present=True):
            return {"date":date,"monitoring":{"complete":complete,"overtime_seconds":seconds},
                    "source_conflicts":["conflict"] if conflicts else [],"is_future":future,"has_attendance_entries":present}
        rows=[row("2026-10-01",3605),row("2026-10-02",7200),row("2026-10-03",0),
              row("2026-10-04",500,conflicts=True),row("2026-10-05",None,complete=False),
              row("2026-10-06",None,present=False),row("2026-12-21",99999,future=True)]
        with patch("app.attendance_insights.today",return_value=dt.date(2026,12,20)), \
             patch("app.attendance_insights.employee_info",return_value=DIRECTORY[0]), \
             patch("app.attendance_insights.read_days",return_value=iter(rows)) as reader:
            data=overtime_summary("025",dt.date(2026,10,1),dt.date(2026,12,25))
            self.assertEqual(data["total_seconds"],10805)
            self.assertEqual(data["counted_days"],3)
            self.assertEqual(data["overtime_days"],2)
            self.assertEqual(data["held_dates"],["2026-10-04","2026-10-05"])
            reader.assert_called_once_with("025",dt.date(2026,10,1),dt.date(2026,12,20))
        with patch("app.attendance_insights.today",return_value=dt.date(2026,12,20)), \
             patch("app.attendance_insights.employee_info",return_value=DIRECTORY[0]), \
             patch("app.attendance_insights.read_days",return_value=iter([])):
            self.assertIsNone(overtime_summary("025",dt.date(2026,10,1),dt.date(2026,12,20))["total_seconds"])

    def test_general_answer_and_followup_use_actual_provider_output(self):
        with patch("app.conversational_assistant.provider_reply",side_effect=[model_text("A noun names a person, place, or thing. Want an example?"),model_text("A book is a noun.")]) as remote:
            first=chat_answer(ChatInput(message="What is a noun?"),USER)
            self.assertIn("Want an example?",first["answer"])
            next_turn=chat_answer(ChatInput(message="Yes please",conversation_id=first["conversation_id"]),USER)
            self.assertEqual(next_turn["answer"],"A book is a noun.")
            sent=remote.call_args.args[0]
            self.assertEqual([item["role"] for item in sent],["user","assistant","user"])
            self.assertIn("Want an example?",sent[1]["content"])
    def test_verified_result_is_calculated_locally_and_available_in_local_followups(self):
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
            self.assertNotIn("Verified local result:",subsequent)
            self.assertIn("987654.32",subsequent)
            self.assertIn("12h 45m",subsequent)
            self.assertNotIn("Example",subsequent)
            self.assertNotIn("Local offset lookup for employee_1",subsequent)
            self.assertEqual(CHATS[first["conversation_id"]].history[-3]["record_plan"]["arguments"]["kind"],"offset")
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
        with patch.dict(os.environ,{"NCSC_ASSISTANT_OLLAMA_ENABLED":"false"}),patch("app.conversational_assistant.provider_reply") as remote:
            self.assertFalse(available(USER))
            with self.assertRaises(HTTPException) as err:
                chat_answer(ChatInput(message="Explain a noun"),USER)
            self.assertEqual(err.exception.status_code,503);remote.assert_not_called()
    def test_provider_uses_only_loopback_with_bounded_resources(self):
        fake=io.BytesIO(json.dumps({"done":True,"message":{"role":"assistant","content":"Hello!","thinking":"private"}}).encode())
        with patch("app.conversational_assistant.OPENER.open",return_value=fake) as request:
            result=provider_reply([{"role":"user","content":"Hello"}],"Today: 2026-12-20")
        self.assertEqual(result,model_text("Hello!"))
        req=request.call_args.args[0];body=json.loads(req.data)
        self.assertEqual(req.full_url,"http://127.0.0.1:11434/api/chat")
        self.assertIsNone(req.get_header("Authorization"))
        self.assertEqual(body["model"],"qwen3:1.7b")
        self.assertFalse(body["stream"]);self.assertFalse(body["think"])
        self.assertEqual(body["keep_alive"],"10m")
        self.assertEqual(body["options"]["num_ctx"],4096)
        self.assertEqual(body["tools"][0]["function"]["name"],"lookup_records")
        self.assertEqual(body["messages"][0]["role"],"system")
        self.assertIn("ARIA",body["messages"][0]["content"])
        self.assertNotIn("test-only",json.dumps(body))

    def test_status_does_not_generate_or_send_keys(self):
        with patch("app.conversational_assistant.OPENER.open",return_value=io.BytesIO(b'{"models":[{"name":"qwen3:1.7b"}]}')) as req:
            self.assertEqual(status(USER)["state"],"ready")
            self.assertEqual(req.call_args.args[0].full_url,"http://127.0.0.1:11434/api/tags")
            self.assertEqual(req.call_args.args[0].method,"GET")
            self.assertEqual(req.call_count,1)
        with patch("app.conversational_assistant._request",return_value={"models": []}):
            self.assertEqual(status(USER)["state"],"model_missing")
        with patch("app.conversational_assistant._request",side_effect=ConnectionRefusedError):
            self.assertEqual(status(USER)["state"],"offline")
        with patch("app.conversational_assistant._request") as req:
            self.assertEqual(status({"role":"viewer"})["state"],"unauthorized")
            with patch.dict(os.environ,{"NCSC_ASSISTANT_OLLAMA_MODEL":"qwen3:cloud"}):
                self.assertEqual(status(USER)["state"],"invalid_model")
                with self.assertRaises(HTTPException):
                    chat_answer(ChatInput(message="Explain a noun"),USER)
            req.assert_not_called()

    def test_legacy_cloud_routing_is_disabled_when_aria_is_enabled(self):
        from app.records_assistant import remote_enabled
        self.assertFalse(remote_enabled())

    def test_native_ollama_tool_call_with_optional_fields_omitted(self):
        response={"done":True,"message":{"role":"assistant","content":"","tool_calls":[{"function":{
            "name":"lookup_records","arguments":{"kind":"internship","employee":"employee_1"}}}]}}
        with patch("app.conversational_assistant._request",return_value=response), patch("app.conversational_assistant.local_answer",return_value={"answer":"Verified 42 hours","sources":["DTR"]}) as query:
            result=chat_answer(ChatInput(message="How many hours has Juan Example rendered?",context_month="2026-10"),USER)
            self.assertEqual(result["answer"],"Verified 42 hours")
            self.assertEqual(query.call_args.args[0].employee_code,"025")
            self.assertEqual(query.call_args.args[0].start_date,dt.date(2026,10,1))
            self.assertFalse(query.call_args.args[0].use_openai)

    def test_failure_releases_slot_and_never_falls_back_to_cloud(self):
        with patch("app.conversational_assistant._request",side_effect=ConnectionRefusedError) as req:
            with self.assertRaises(HTTPException) as err:
                chat_answer(ChatInput(message="Explain a noun"),USER)
            self.assertEqual(err.exception.status_code,502)
            self.assertEqual(req.call_count,1)
        self.assertTrue(MODEL_SLOT.acquire(blocking=False))
        try:
            with patch("app.conversational_assistant._request") as req:
                with self.assertRaises(HTTPException) as busy:
                    provider_reply([{"role":"user","content":"Hello"}],"")
                self.assertEqual(busy.exception.status_code,429)
                req.assert_not_called()
        finally:
            MODEL_SLOT.release()

    def test_model_missing_and_thinking_only_are_explicit_errors(self):
        not_found=urllib.error.HTTPError("http://127.0.0.1:11434/api/chat",404,"not found",{},None)
        for value,expected in [(not_found,503),({"done":True,"message":{"thinking":"thinking","content":""}},502)]:
            with patch("app.conversational_assistant._request",side_effect=value if isinstance(value,Exception) else None, return_value=value):
                with self.assertRaises(HTTPException) as err:
                    provider_reply([{"role":"user","content":"Hello"}],"")
                self.assertEqual(err.exception.status_code,expected)

    def test_history_budget_preserves_complete_recent_turns(self):
        history=[{"role":role,"content":"a"*1000} for _ in range(8) for role in ("user","assistant")]
        recent=_recent_history(history,"b"*2500)
        self.assertLessEqual(sum(len(item["content"]) for item in recent),MAX_HISTORY_CHARS)
        self.assertEqual([item["role"] for item in recent],["user","assistant","user"])

    def test_loopback_http_transport_with_simulated_ollama(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        calls=[]
        class LocalOllama(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def respond(self, value):
                encoded=json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            def do_GET(self):
                calls.append(self.path)
                if self.path=="/api/tags":
                    self.respond({"models":[{"name":"qwen3:1.7b"}]})
                else:
                    self.send_response(302)
                    self.send_header("Location","/api/tags")
                    self.end_headers()
            def do_POST(self):
                calls.append(self.path)
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.headers.get("Authorization") is None
                assert body["model"]=="qwen3:1.7b"
                self.respond({"done":True,"message":{"role":"assistant","content":"Hello from the local test server!"}})
        server=ThreadingHTTPServer(("127.0.0.1",0),LocalOllama)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            url=f"http://127.0.0.1:{server.server_port}"
            with patch("app.conversational_assistant.OLLAMA_URL",url):
                self.assertTrue(status(USER)["available"])
                answer=chat_answer(ChatInput(message="Explain a noun"),USER)
                self.assertEqual(answer["answer"],"Hello from the local test server!")
                # Even a same-host redirect must never be followed.
                from app.conversational_assistant import _request
                with self.assertRaises(urllib.error.HTTPError):
                    _request("/redirect")
                self.assertEqual(calls,["/api/tags","/api/chat","/redirect"])
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    def test_unsupported_model_action_never_executes(self):
        with patch("app.conversational_assistant.provider_reply",return_value=[{"type":"function_call","name":"delete_employee","arguments":"{}"}]),patch("app.conversational_assistant.local_answer") as query:
            with self.assertRaises(HTTPException) as err:
                chat_answer(ChatInput(message="Delete everything"),USER)
            self.assertEqual(err.exception.status_code,502);query.assert_not_called()


class AriaApiTests(unittest.TestCase):
    def test_aria_http_session_csrf_and_permissions(self):
        import tempfile
        from contextlib import closing
        from fastapi.testclient import TestClient
        from app.db import initialize, connect
        from app.security import hash_password

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{
            "DATABASE_PATH":tmp+"/aria-test.sqlite3",
            "SECRET_KEY":"unit-test-local-secret-with-more-than-thirty-two-characters",
            "NCSC_ASSISTANT_OLLAMA_ENABLED":"true",
            "NCSC_ASSISTANT_OLLAMA_MODEL":"qwen3:1.7b",
            "COOKIE_HTTPS_ONLY":"false",
        }):
            from app.main import app
            initialize()
            with closing(connect()) as con, con:
                con.executemany("INSERT INTO users(username,password_hash,role) VALUES(?,?,?)", [
                    ("aria-admin",hash_password("fictional-admin-password"),"admin"),
                    ("aria-reviewer",hash_password("fictional-reviewer-password"),"reviewer")])
            # TestClient without lifespan keeps the unrelated device workers off.
            client=TestClient(app)
            CHATS.clear()
            try:
                self.assertEqual(client.get("/api/records-assistant/status").status_code,401)
                login=client.post("/api/login",json={"username":"aria-admin","password":"fictional-admin-password"})
                self.assertEqual(login.status_code,200)
                headers={"X-CSRF-Token":login.json()["csrf"]}
                with patch("app.conversational_assistant._request", side_effect=[
                    {"models":[{"name":"qwen3:1.7b"}]},
                    {"done":True,"message":{"role":"assistant","content":"Hello! I'm ARIA."}},
                    {"done":True,"message":{"role":"assistant","content":"Yes, I can speak Taglish."}},
                ]) as ollama:
                    self.assertTrue(client.get("/api/records-assistant/status").json()["available"])
                    self.assertEqual(client.post("/api/records-assistant/chat",json={"message":"Hi"}).status_code,403)
                    first=client.post("/api/records-assistant/chat",headers=headers,json={"message":"What can you do?"})
                    self.assertEqual(first.status_code,200)
                    self.assertIn("ARIA",first.json()["answer"])
                    second=client.post("/api/records-assistant/chat",headers=headers,json={
                        "message":"Can you speak Taglish?","conversation_id":first.json()["conversation_id"]})
                    self.assertEqual(second.status_code,200)
                    self.assertIn("Taglish",second.json()["answer"])
                    self.assertEqual(ollama.call_args.args[1]["messages"][-2]["content"],"Hello! I'm ARIA.")
                    login=client.post("/api/login",json={"username":"aria-reviewer","password":"fictional-reviewer-password"})
                    self.assertEqual(login.status_code,200)
                    self.assertEqual(client.get("/api/records-assistant/status").json()["state"],"unauthorized")
                    self.assertEqual(client.post("/api/records-assistant/chat",headers={"X-CSRF-Token":login.json()["csrf"]},
                        json={"message":"Show payroll"}).status_code,403)
                    self.assertEqual(ollama.call_count,3)
            finally:
                client.close()
                CHATS.clear()


if __name__=="__main__":unittest.main()
