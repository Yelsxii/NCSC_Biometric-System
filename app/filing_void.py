"""Audited void requests for completed filings."""
from contextlib import closing
from datetime import datetime,timedelta,timezone
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,Field
from app.db import connect

Kind=Literal["leave","aja","travel"]

class VoidRequestInput(BaseModel):
    model_config={"extra":"forbid","str_strip_whitespace":True}
    reason:str=Field(min_length=3,max_length=500)

class VoidDecisionInput(BaseModel):
    model_config={"extra":"forbid"}
    request_id:int=Field(gt=0,strict=True)
    decision:Literal["approved","declined"]
    verified:bool=Field(default=False,strict=True)

def void_state(con,kind,reference,eligible):
    row=con.execute("""SELECT id,reason,decision,requested_at,decided_at FROM filing_void_requests
        WHERE kind=? AND reference=? ORDER BY id DESC LIMIT 1""",(kind,reference)).fetchone()
    pending=bool(row and row["decision"]=="pending")
    voided=bool(row and row["decision"]=="approved")
    return {"void_request":dict(row) if row else None,"void_requested":pending,
            "voided":voided,"can_request_void":bool(eligible and not pending and not voided)}

def pending_request(con,kind,reference,request_id):
    row=con.execute("""SELECT * FROM filing_void_requests WHERE kind=? AND reference=?
        AND id=? AND decision='pending'""",(kind,reference,request_id)).fetchone()
    if not row:
        raise HTTPException(409,"This void request is no longer pending. Reopen the filing.")
    return row

def decide_request(con,kind,reference,request_id,decision,actor):
    pending_request(con,kind,reference,request_id)
    con.execute("""UPDATE filing_void_requests SET decision=?,decided_by=?,decided_at=CURRENT_TIMESTAMP
        WHERE id=? AND decision='pending'""",(decision,actor,request_id))

def lookup_completed(con,kind,reference,code=None):
    table={"leave":"leave_applications","aja":"aja_filings","travel":"travel_orders"}[kind]
    row=con.execute(f"SELECT * FROM {table} WHERE reference=?"+(" AND employee_code=?" if code is not None else ""),
        (reference,code) if code is not None else (reference,)).fetchone()
    if not row:
        raise HTTPException(404,"Filing not found.")
    today=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    if kind=="leave":
        from app.leave_management import lifecycle
        eligible=lifecycle(con,row)["can_void_completed"]
    elif kind=="aja":
        last=con.execute("SELECT MAX(business_date) FROM aja_filing_days WHERE filing_id=?",(row["id"],)).fetchone()[0]
        eligible=bool(last and last<today and con.execute("SELECT 1 FROM aja_filing_reviews WHERE filing_id=? AND decision='approved'",(row["id"],)).fetchone()
            and not con.execute("SELECT 1 FROM aja_filing_cancellations WHERE filing_id=?",(row["id"],)).fetchone()
            and not con.execute("SELECT 1 FROM aja_filing_deletions WHERE filing_id=?",(row["id"],)).fetchone()
            and not con.execute("SELECT 1 FROM aja_cancellation_requests WHERE filing_id=? AND decision='pending'",(row["id"],)).fetchone())
    else:
        eligible=row["status"]=="approved" and row["end_date"]<today and not con.execute("SELECT 1 FROM travel_cancellation_requests WHERE order_id=? AND decision='pending'",(row["id"],)).fetchone()
    if not eligible:
        raise HTTPException(409,"Only a completed or verified ended filing can be voided.")
    return row

def request_void(kind,reference,payload,user):
    with closing(connect()) as con,con:
        con.execute("BEGIN IMMEDIATE")
        row=lookup_completed(con,kind,reference,user["employee_code"])
        if not void_state(con,kind,reference,True)["can_request_void"]:
            raise HTTPException(409,"A void request is already pending or approved.")
        cur=con.execute("""INSERT INTO filing_void_requests(kind,reference,employee_code,requested_by,reason)
            VALUES(?,?,?,?,?)""",(kind,reference,row["employee_code"],user["id"],payload.reason))
        if kind=="aja":
            con.execute("DELETE FROM aja_hr_archive WHERE reference=?",(reference,))
            con.execute("DELETE FROM aja_hr_seen WHERE reference=?",(reference,))
            con.execute("DELETE FROM aja_employee_filing_archive WHERE filing_id=?",(row["id"],))
        elif kind=="travel":
            con.execute("DELETE FROM travel_hr_archive WHERE order_id=?",(row["id"],))
            con.execute("DELETE FROM travel_employee_archive WHERE order_id=?",(row["id"],))
            con.execute("DELETE FROM filing_hr_seen WHERE kind='travel' AND reference=?",(reference,))
        else:
            con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action)
                VALUES(?,'employee',?,'void_requested')""",(reference,user["id"]))
            con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action)
                VALUES(?,'employee',?,'restored')""",(reference,user["id"]))
            con.execute("DELETE FROM filing_hr_seen WHERE kind='leave' AND reference=?",(reference,))
        return {"request_id":cur.lastrowid,"void_requested":True}

def review_void(kind,reference,payload,actor):
    if payload.decision=="approved" and not payload.verified:
        raise HTTPException(422,"Verify the authorized correction before approval.")
    if kind=="leave":
        from app.leave_management import LeaveReview,review_leave
        return review_leave(reference,LeaveReview(action="void_completed_leave" if payload.decision=="approved" else "decline_void",
            void_request_id=payload.request_id,note="Authorized void request review",signed_decision_verified=payload.verified,
            utilization_verified=payload.verified),actor)
    with closing(connect()) as con,con:
        con.execute("BEGIN IMMEDIATE")
        pending_request(con,kind,reference,payload.request_id)
        row=lookup_completed(con,kind,reference)
        if payload.decision=="approved":
            if kind=="aja":
                con.execute("UPDATE aja_filings SET fingerprint=? WHERE id=?",("voided:"+reference+":"+row["fingerprint"],row["id"]))
            else:
                con.execute("UPDATE travel_orders SET status='cancelled',cancelled_at=CURRENT_TIMESTAMP WHERE id=?",(row["id"],))
        decide_request(con,kind,reference,payload.request_id,payload.decision,actor)
        return {"voided":payload.decision=="approved","void_requested":False}
