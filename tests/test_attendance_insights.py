"""Local domain regression tests: fictional data, real SQLite, no hardware/API."""
import datetime as dt
import io
import os
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from fastapi import HTTPException
from app.db import connect, initialize
from app.attendance_insights import (
    AssessmentInput, InternshipInput, OffsetAction, OffsetDecision, assessment,
    decide_offset, internship_progress, qualifying_record, read_days, record_action,
    revision, save_internship,
)
from app.offset_report import pdf_report, docx_report, pdf_fonts, report_preview, report_content
from app.profiles import RegistrationInput, ProfileUpdateInput, save_profile, get_profile, suggest_device_alias


def day(date, times=("07:27:00","12:00:00","12:30:00","21:19:00"), total=772, ot=292, conflicts=False):
    return {"date":date,"display_slots":{key:{"happened_at":date+" "+stamp} for key,stamp in zip(("am_in","am_out","pm_in","pm_out"),times)},
            "monitoring":{"complete":True,"total_seconds":total*60,"overtime_seconds":ot*60},
            "is_future":False,"is_weekend":False,"calendar":{"holiday_name":""},"work_plan":{"scheduled":[(480,720),(780,1020)],"required_minutes":480},
            "has_attendance_entries":True,"source_conflicts":["conflict"] if conflicts else [],"remark_issues":[]}


class InsightsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{"DATABASE_PATH":self.tmp.name+"/test.db"})
        self.env.start();initialize()
        self.clock=patch("app.attendance_insights.today",return_value=dt.date(2026,12,19));self.clock.start()
        with closing(connect()) as con,con:
            self.actor=con.execute("INSERT INTO users(username,password_hash,role) VALUES('qa','fake','admin')").lastrowid
        self.fields=dict(first_name="Juan",middle_name="A.",last_name="Example",employment_type="OJT",
                         department="Operations Division (OPS)",position="OJT",device_enrollment_confirmed=True)
        save_profile("025", RegistrationInput(employee_code="025", **self.fields,
            internship=InternshipInput(required_minutes=30000,start_date="2026-10-22")),self.actor,True)
        self.rows=[day("2026-10-22"),day("2026-10-23",("08:26:00","12:00:00","12:30:00","21:29:00"),723,243),
                   day("2026-10-24",conflicts=True)]
        self.reader=patch("app.attendance_insights.read_days",side_effect=lambda code,first,last:iter([d for d in self.rows if first.isoformat()<=d["date"]<=last.isoformat()]))
        self.reader.start()
        self.policy=AssessmentInput(employee_code="025",start_date="2026-10-22",end_date="2026-10-24",offset_date="2026-12-19",requested_minutes=480)
    def tearDown(self):
        self.reader.stop();self.clock.stop();self.env.stop();self.tmp.cleanup()
    def action(self, data, kind):
        return record_action(OffsetAction(assessment=self.policy,assessment_token=data["assessment_token"],reference="HR-APPROVAL-QA"),self.actor,kind)
    def test_reference_report_and_ledger(self):
        data=assessment(self.policy)
        self.assertEqual(data["recorded_minutes"],528)
        self.assertEqual(data["remaining_assessment_minutes"],48)
        self.assertEqual(data["held_dates"],["2026-10-24"])
        self.assertEqual(data["available_minutes"],0)
        with self.assertRaises(HTTPException): self.action(data,"reserve")
        data=self.action(data,"approve");self.assertEqual(data["available_minutes"],528)
        repeated=self.action(data,"approve");self.assertEqual(repeated["available_minutes"],528)
        data=self.action(repeated,"reserve")
        self.assertEqual(data["reserved_minutes"],480);self.assertEqual(data["available_minutes"],48)
        with self.assertRaises(HTTPException):self.action(data,"reserve")
        tx=data["history"][0]["id"]
        decide_offset(tx,OffsetDecision(decision="used",reference="HR USED QA"),self.actor)
        data=assessment(self.policy)
        self.assertEqual(data["used_minutes"],480);self.assertEqual(data["reserved_minutes"],0)
        with self.assertRaises(HTTPException):decide_offset(tx,OffsetDecision(decision="released",reference="QA release"),self.actor)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],0)
    def test_release_reuses_only_unused_credit(self):
        data=self.action(self.action(assessment(self.policy),"approve"),"reserve")
        decide_offset(data["history"][0]["id"],OffsetDecision(decision="released",reference="Cancelled QA"),self.actor)
        self.assertEqual(assessment(self.policy)["available_minutes"],528)
        result=self.action(assessment(self.policy),"reserve")
        self.assertEqual(result["available_minutes"],48)
        self.assertEqual([t["state"] for t in result["history"]],["reserved","released"])
    def test_stale_evidence_and_token_are_held(self):
        first=assessment(self.policy)
        approved=self.action(first,"approve")
        self.assertEqual(approved["available_minutes"],528)
        self.rows[0]["display_slots"]["pm_out"]["happened_at"]="2026-10-22 21:15:00"
        current=assessment(self.policy)
        self.assertEqual(current["stale_minutes"],259)
        self.assertEqual(current["available_minutes"],269)
        with self.assertRaises(HTTPException):self.action(approved,"reserve")
        revised=self.action(current,"approve")
        self.assertEqual(revised["available_minutes"],524)
    def test_offset_pdf_requires_installed_fonts(self):
        with patch.dict(os.environ,{"LEAVE_REPORT_GOTHIC_FONT":self.tmp.name+"/missing.ttf","LEAVE_REPORT_GOTHIC_BOLD_FONT":self.tmp.name+"/missing-bold.ttf"}):
            with self.assertRaises(HTTPException) as error:
                pdf_fonts()
            self.assertEqual(error.exception.status_code,503)
            self.assertIn("Century Gothic",error.exception.detail)

    def test_criteria_and_schedule_are_not_hardcoded(self):
        row=day("2026-10-22")
        row["work_plan"]["scheduled"]=[(540,720),(780,1080)]
        self.assertEqual(qualifying_record(row,self.policy)["after_minutes"],199)
        higher=self.policy.model_copy(update={"min_after_minutes":240})
        self.assertFalse(qualifying_record(row,higher)["qualified"])
        self.assertIsNone(qualifying_record(day("2026-10-22",conflicts=True),self.policy))
    def test_ojt_counts_all_rendered_hours_even_with_legacy_cap(self):
        progress=internship_progress("025")
        self.assertEqual(progress["rendered_minutes"],1495)
        self.assertEqual(progress["credited_minutes"],1495)
        self.assertEqual(progress["remaining_minutes"],28505)
        self.assertTrue(progress["include_overtime"])
        self.assertEqual(progress["held_dates"],["2026-10-24"])
        # Existing program configuration is retained; the OJT rule is effective
        # automatically and does not require editing each trainee's profile.
        before=get_profile("025")["internship"]
        self.assertEqual(before["required_minutes"],30000)
        self.assertFalse(before["include_overtime"])
        self.assertEqual(get_profile("025")["internship"],before)
        self.assertEqual(suggest_device_alias("JGOMEZ")["first_initial"],"J")
        self.assertEqual(suggest_device_alias("JGOMEZ")["last_name"],"GOMEZ")

    def test_ojt_sheet_total_and_individual_requirements(self):
        # Eighteen validated dates: 157h20m total; old 8h cap = 144h.
        dates=["2026-11-17","2026-11-18","2026-11-19","2026-11-20",
               "2026-11-23","2026-11-24","2026-11-25","2026-11-26","2026-11-27",
               "2026-12-01","2026-12-02","2026-12-03","2026-12-04","2026-12-07",
               "2026-12-09","2026-12-10","2026-12-11","2026-12-14"]
        self.rows=[day(date,total=525 if i<17 else 515) for i,date in enumerate(dates)]
        with closing(connect()) as con,con:
            save_internship(con,"025",InternshipInput(required_minutes=31200,
                start_date="2026-11-17",daily_limit_minutes=480,include_overtime=False),self.actor)
        result=internship_progress("025")
        self.assertEqual((result["required_minutes"],result["rendered_minutes"],result["remaining_minutes"]),
                         (31200,9440,21760))
        self.assertEqual(result["credited_minutes"],9440)
        self.assertEqual(result["estimated_days"],46)
        # Another OJT has a different target and later start; never assume 520h.
        fields={**self.fields,"first_name":"Second"}
        save_profile("026",RegistrationInput(employee_code="026",**fields,
            internship=InternshipInput(required_minutes=24000,start_date="2026-12-14")),self.actor,True)
        another=internship_progress("026")
        self.assertEqual((another["required_minutes"],another["rendered_minutes"],another["remaining_minutes"]),
                         (24000,515,23485))
        save_profile("027",RegistrationInput(employee_code="027",**{**fields,"first_name":"Unconfigured"}),self.actor,True)
        self.assertEqual(internship_progress("027"),{"applicable":True,"configured":False})

    def test_official_activity_counts_once_for_ojt_not_offset(self):
        from app.attendance import apply_official_activity
        activity={"name":"General Assembly","document":"Attendance Sheet","reference":"","credited_minutes":480}
        blank={"date":"2026-10-25","review":{"official_activity":activity},"monitoring":{},
               "display_slots":{},"work_plan":{"required_minutes":480},"is_future":False}
        apply_official_activity(blank)
        self.rows.append(blank)
        result=internship_progress("025")
        self.assertEqual(result["credited_minutes"],1495+480)
        self.assertEqual(result["rendered_minutes"],1495+480)
        self.assertIsNone(qualifying_record(blank,self.policy))
        # A newly imported scan holds the approved activity, without counting twice.
        conflict={**blank,"review":{"official_activity":activity},"scans":[{"id":1}],
                  "has_attendance_entries":True,"monitoring":{}}
        conflict.pop("official_activity")
        apply_official_activity(conflict)
        self.rows[-1]=conflict
        result=internship_progress("025")
        self.assertEqual(result["credited_minutes"],1495)
        self.assertIn("2026-10-25",result["held_dates"])

    def test_gip_preserves_configured_overtime_policy(self):
        with closing(connect()) as con,con:
            con.execute("UPDATE employee_profiles SET employment_type='GIP' WHERE employee_code='025'")
        result=internship_progress("025")
        self.assertFalse(result["include_overtime"])
        self.assertEqual(result["rendered_minutes"],1495)
        self.assertEqual(result["credited_minutes"],960)
        self.assertEqual(result["remaining_minutes"],29040)
        with closing(connect()) as con,con:
            save_internship(con,"025",InternshipInput(required_minutes=30000,start_date="2026-10-22",include_overtime=True),self.actor)
        self.assertEqual(internship_progress("025")["credited_minutes"],1495)
    def test_document_export(self):
        data=assessment(self.policy)
        from pypdf import PdfReader
        from docx import Document
        # Exercise the PDF generator with packaged test fonts on hosts without
        # licensed Century Gothic; production uses the existing leave font paths.
        from pathlib import Path
        import reportlab
        fonts=Path(reportlab.__file__).parent/"fonts"
        with patch.dict(os.environ,{"LEAVE_REPORT_GOTHIC_FONT":str(fonts/"Vera.ttf"),"LEAVE_REPORT_GOTHIC_BOLD_FONT":str(fonts/"VeraBd.ttf")}):
            import base64
            import hashlib
            positions={"prepared_position":"Administrative Assistant", "reviewed_position":"Administrative Officer"}
            first=pdf_report(data,"QA","HR",**positions)
            self.assertEqual(first,pdf_report(data,"QA","HR",**positions))
            pdf=PdfReader(io.BytesIO(first))
            preview=report_preview(data,"QA","HR",**positions)
            self.assertEqual(base64.b64decode(preview["pdf"]),first)
            self.assertEqual(preview["version"],hashlib.sha256(first).hexdigest())
            self.assertEqual(len(preview["previews"]),len(pdf.pages))
            self.assertEqual(base64.b64decode(preview["previews"][0])[:8], bytes.fromhex("89504e470d0a1a0a"))
            with self.assertRaises(HTTPException) as stale:
                report_preview(data,"QA changed","HR",print_ready=True,version=preview["version"],**positions)
            self.assertEqual(stale.exception.status_code,409)
            with self.assertRaises(HTTPException) as stale_position:
                report_preview(data,"QA","HR",prepared_position="Different position",reviewed_position=positions["reviewed_position"],print_ready=True,version=preview["version"])
            self.assertEqual(stale_position.exception.status_code,409)
            printable=report_preview(data,"QA","HR",print_ready=True,version=preview["version"],**positions)
            self.assertEqual(printable["version"],preview["version"])
            self.assertEqual(len(printable["previews"]),len(pdf.pages))
            self.assertNotIn("pdf",printable)
        text=" ".join(page.extract_text() for page in pdf.pages)
        self.assertIn("OVERTIME AND OFFSET ASSESSMENT REPORT",text)
        self.assertIn("Administrative Assistant",text)
        self.assertIn("Administrative Officer",text)
        self.assertIn("8h 48m",text)
        self.assertIn("0h 48m",text)
        self.assertEqual(len(pdf.pages),1)
        self.assertAlmostEqual(float(pdf.pages[0].mediabox.width),595.28,places=1)
        self.assertIn("7:27 AM",text)
        self.assertNotIn("Available approved balance",text)
        self.assertNotIn("Approved credits",text)
        self.assertNotIn("excluded pending",text)
        self.assertIn("48 minutes remains"," ".join(text.split()))
        identity, rows, balance, findings=report_content(data)
        self.assertEqual(len(balance),4)
        self.assertEqual(len(findings),2)
        self.assertTrue(all(";" not in line and "verification" not in line for line in findings))
        doc=Document(io.BytesIO(docx_report(data,"QA","HR",**positions)))
        self.assertTrue(any("OVERTIME AND OFFSET ASSESSMENT REPORT" in p.text for p in doc.paragraphs))
        self.assertTrue(any("8h 48m" in c.text for t in doc.tables for r in t.rows for c in r.cells))
        self.assertEqual(doc.styles["Normal"].font.name,"Century Gothic")
        self.assertEqual(len(doc.tables),3)
        self.assertEqual([len(t.columns) for t in doc.tables],[2,6,2])
        self.assertEqual(doc.tables[1].cell(1,1).text,"7:27 AM\n12:00 PM")
        self.assertEqual(doc.tables[1].rows[-1].cells[0].text,"Total")
        self.assertEqual(doc.tables[2].rows[-1].cells[0].text,"Remaining overtime")
        self.assertEqual(len(doc.tables[2].rows),4)
        signatures=[p for p in doc.paragraphs if p.text.startswith(("Prepared by:", "Reviewed by:"))]
        self.assertEqual(len(signatures),2)
        self.assertIn("Administrative Assistant",[p.text for p in doc.paragraphs])
        self.assertIn("Administrative Officer",[p.text for p in doc.paragraphs])
        self.assertTrue(all(p.paragraph_format.space_before.pt==36 for p in signatures))
        self.assertTrue(all(p.runs[-1].bold for p in signatures))
        self.assertTrue(doc.tables[1].cell(0,0).paragraphs[0].runs[0].bold)
        self.assertEqual(doc.tables[1].cell(1,1).paragraphs[0].runs[0].font.name,"Century Gothic")
        self.assertEqual(assessment(self.policy)["approved_minutes"],0)
    def test_retired_chat_table_is_removed_without_touching_hr_data(self):
        # Preserve actual approved and reserved offset records as well as profiles.
        approved=self.action(assessment(self.policy),"approve")
        self.action(approved,"reserve")
        # Simulate a database that had chat enabled before this upgrade.
        with closing(connect()) as con,con:
            self.assertIsNone(con.execute("SELECT name FROM sqlite_master WHERE name='aria_conversations'").fetchone())
            con.execute("""CREATE TABLE aria_conversations (
                token TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                owner_username TEXT NOT NULL, owner_role TEXT NOT NULL, model_history_json TEXT NOT NULL,
                people_json TEXT NOT NULL, transcript_json TEXT NOT NULL, updated_at REAL NOT NULL)""")
            con.execute("INSERT INTO aria_conversations VALUES(?,?,?,?,?,?,?,?)",
                        ("old-token",self.actor,"qa","admin","[]","[]","old chat",1))
            con.execute("CREATE INDEX idx_aria_conversations_owner ON aria_conversations(owner_id,updated_at)")
            def snapshot():
                names = ("users","employees","employee_profiles","internship_programs","offset_credits","offset_transactions","offset_allocations","punches","leave_applications","payroll_salary_changes")
                return {name: [tuple(r) for r in con.execute('SELECT * FROM '+name)]
                        for name in names if con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone()}
            before = snapshot()
        initialize()
        initialize()
        with closing(connect()) as con:
            self.assertEqual(snapshot(),before)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('aria_conversations','idx_aria_conversations_owner')").fetchone()[0],0)
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0],"ok")
    def test_single_row_revision(self):
        with closing(connect()) as con,con:
            before=revision(con)
            con.execute("UPDATE employees SET display_name=display_name WHERE employee_code='025'")
            self.assertEqual(revision(con),before)
            con.execute("UPDATE employees SET display_name='Juan B. Example' WHERE employee_code='025'")
            self.assertGreater(revision(con),before)


if __name__=="__main__":unittest.main()
