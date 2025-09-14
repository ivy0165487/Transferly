
from fastapi import APIRouter, Request, HTTPException, Depends
from fastapi.responses import JSONResponse
from .config import settings
from .db import SessionLocal
from .models import User, PaymentRequest
from datetime import datetime
import uuid

router = APIRouter(prefix="/billing", tags=["billing"])

from .auth import get_current_user

@router.post("/checkout")
async def checkout(request: Request):
    # ✅ Always use the logged-in user
    session_user = get_current_user(request)
    if not session_user:
        raise HTTPException(401, "Login required")

    email = session_user.email
    plan = "premium"

    # Create payment request record
    with SessionLocal() as db:
        payment_id = str(uuid.uuid4())[:8]
        payment_request = PaymentRequest(
            id=payment_id,
            email=email,
            plan=plan,
            amount=10.00,
            status="pending"
        )
        db.add(payment_request)
        db.commit()

    return {
        "payment_id": payment_id,
        "instructions": f"Please send $10 to Google Pay: olehty4@gmail.com\n\nInclude this payment ID in the note: {payment_id}\n\nAfter payment, it will be processed within 24 hours.",
        "google_pay_email": "olehty4@gmail.com",
        "amount": "$10",
        "payment_reference": payment_id
    }


# Manual payment processing endpoint
@router.post("/process-payment/{payment_id}")
async def process_payment(payment_id: str):
    """Admin endpoint to manually mark payment as processed after verifying Google Pay"""
    with SessionLocal() as db:
        payment_request = db.query(PaymentRequest).filter_by(id=payment_id).first()
        if not payment_request:
            raise HTTPException(404, "Payment request not found")
        
        if payment_request.status == "completed":
            return {"message": "Payment already processed"}
        
        # Mark payment as completed
        payment_request.status = "completed"
        payment_request.processed_at = datetime.utcnow()
        
        # Update or create user
        user = db.query(User).filter_by(email=payment_request.email).first()
        if not user:
            user = User(email=payment_request.email, plan=payment_request.plan)
            db.add(user)
        else:
            user.plan = payment_request.plan
        
        db.commit()
        
        return {"message": "Payment processed successfully", "user_plan": user.plan}

@router.get("/payment-status/{payment_id}")
async def get_payment_status(payment_id: str):
    """Check the status of a payment"""
    with SessionLocal() as db:
        payment_request = db.query(PaymentRequest).filter_by(id=payment_id).first()
        if not payment_request:
            raise HTTPException(404, "Payment request not found")
        
        return {
            "payment_id": payment_request.id,
            "status": payment_request.status,
            "plan": payment_request.plan,
            "amount": payment_request.amount
        }
