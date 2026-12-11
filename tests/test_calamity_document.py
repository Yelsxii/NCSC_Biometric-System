"""Calamity Form 6: active-filing export guards and optional installed Folio smoke test.

The official Excel-derived template and licensed Windows font stay on the host.
All accounts and leave records in these tests are fictional and isolated.
"""
from contextlib import closing
from io import BytesIO
from pathlib import Path
import os

import pytest
from app.db import connect
from app.security import hash_password
from app.leave_print import TEMPLATE, build_leave_pdf


@pytest.fixture
def calamity_filing(admin):
    client, hr = admin
    with closing(connect()) as con, con:
        actor=con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()[0]
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                    ("987653","Fictional Calamity Tester","Test Division"))
        con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,?)",
                    ("987653","Fictional","Tester","Permanent","Officer",actor))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                    ("987653","calamity-doc-test",hash_password("local-calamity-test-password")))
        con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",
                    ("987653","emergency",2026,5000,"2026-07-31","Fictional baseline",actor))
    login=client.post("/api/employee-portal/login",json={"username":"calamity-doc-test","password":"local-calamity-test-password"})
    assert login.status_code==200,login.text
    eh={"X-CSRF-Token":login.json()["csrf"]}
    endpoint="/api/employee-portal/leave/applications"
    response=client.post(endpoint,headers=eh,json={
        "leave_type":"Special Emergency (Calamity) Leave","start_date":"2026-12-01","end_date":"2026-12-03",
        "calamity_date":"2026-11-30","details":"Fictional clean-up in Test Town",
        "session":"full","commutation":"not_requested"})
    assert response.status_code==201,response.text
    return client,hr,eh,response.json()["reference"]


def test_calamity_form6_export_permissions(calamity_filing,monkeypatch):
    client,hr,eh,ref=calamity_filing
    from app import employee_portal as ep
    monkeypatch.setattr(ep,"build_leave_pdf",lambda row:(b"fixture-pdf",[]))
    monkeypatch.setattr(ep,"_render_pdf_images",lambda *args:["front","back"])
    path="/api/employee-portal/leave/applications/"+ref
    doc=path+"/document"
    # Pending export is deliberately retained for routing the original paper form.
    for mode in ({},{"print_ready":True},{"download_ready":True}):
        response=client.get(doc,params=mode)
        assert response.status_code==200,response.text
        assert response.json()["can_export"] is True
    assert client.get(doc,params={"print_ready":True,"download_ready":True}).status_code==400
    review="/api/leave/applications/"+ref+"/review"
    response=client.post(review,headers=hr,json={"action":"record_approved",
        "signed_decision_verified":True,"supporting_documents_verified":True})
    assert response.status_code==200,response.text
    assert client.get(doc,params={"download_ready":True}).status_code==200
    response=client.post(path+"/cancel",headers=eh,json={"expected_status":"approval_recorded"})
    assert response.status_code==200,response.text
    assert client.get(doc).json()["can_export"] is False
    for mode in ("print_ready","download_ready"):
        assert client.get(doc,params={mode:True}).status_code==409
    response=client.post(review,headers=hr,json={"action":"approve_cancellation","utilization_verified":True})
    assert response.status_code==200,response.text
    assert client.get(doc).json()["can_export"] is False
    for mode in ("print_ready","download_ready"):
        assert client.get(doc,params={mode:True}).status_code==409


def test_installed_calamity_form6_folio(calamity_filing):
    font=Path(os.environ.get("LEAVE_ARIAL_BOLD_FONT",str(Path(os.environ.get("WINDIR",r"C:\Windows"))/"Fonts"/"arialbd.ttf")))
    if not all((TEMPLATE/name).is_file() for name in ("blank.pdf","checked.pdf","layout.json")) or not font.is_file():
        pytest.skip("Original installed Form 6 template and Arial Bold are required on the Windows host")
    from app.leave_management import get_leave
    from pypdf import PdfReader
    _,_,_,ref=calamity_filing
    pdf,_=build_leave_pdf(get_leave(ref))
    reader=PdfReader(BytesIO(pdf))
    assert len(reader.pages)==2
    for page in reader.pages:
        assert abs(float(page.mediabox.width)-612)<=1
        assert abs(float(page.mediabox.height)-936)<=1
        assert abs(float(page.cropbox.width)-612)<=1
        assert abs(float(page.cropbox.height)-936)<=1
        assert page.rotation==0
    original=PdfReader(str(TEMPLATE/"blank.pdf"))
    assert reader.pages[1].extract_text()==original.pages[1].extract_text()
    assert reader.trailer["/Root"]["/ViewerPreferences"]["/PrintScaling"]=="/None"


def test_record_based_calamity_entitlement_without_snapshot(calamity_filing):
    client,hr,eh,ref=calamity_filing
    endpoint="/api/employee-portal/leave/applications"
    response=client.post(endpoint+"/"+ref+"/cancel",headers=eh,json={"expected_status":"pending"})
    assert response.status_code==200,response.text
    with closing(connect()) as con, con:
        con.execute("DELETE FROM leave_credit_entries WHERE employee_code=? AND bucket=?",("987653","emergency"))
    payload={"leave_type":"Special Emergency (Calamity) Leave","start_date":"2026-12-01",
        "end_date":"2026-12-03","calamity_date":"2026-11-30","session":"full"}
    quote="/api/employee-portal/leave/computation"
    response=client.get(quote,params=payload)
    assert response.status_code==200,response.text
    result=response.json()
    assert result["working_days"]==3
    ctx=result["emergency_context"]
    assert ctx["record_based"] and ctx["historical_usage_unconfirmed"]
    assert ctx["balance"]==5 and ctx["projected"]==2
    assert ctx["requested"]==3
    response=client.post(endpoint,headers=eh,json=dict(payload,details="Fictional storm clean-up",commutation="not_requested"))
    assert response.status_code==201,response.text
    ref=response.json()["reference"]
    with closing(connect()) as con:
        from app.leave_credits import emergency_context
        ctx=emergency_context(con,"987653",2026)
        assert ctx["remaining"]==2 and ctx["reserved"]==3 and ctx["used"]==0
        assert con.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=? AND bucket=?",("987653","emergency")).fetchone()[0]==0
