import logging
import hmac
import hashlib
import json
from fastapi import APIRouter, Depends, Request, HTTPException, status
from sqlalchemy.orm import Session
from app.database import get_db
from app import models, crud

logger = logging.getLogger("svarp-website.webhooks")

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

@router.post("/payment")
async def payment_webhook(request: Request, db: Session = Depends(get_db)):
    """
    Receives payment notifications from portal-payment for membership & donations.
    """
    body_bytes = await request.body()
    signature = request.headers.get("X-Webhook-Signature")
    
    webhook_secret = "default_webhook_secret"
    if signature and webhook_secret:
        expected_sig = hmac.new(webhook_secret.encode('utf-8'), body_bytes, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected_sig):
            logger.warning("Invalid webhook signature on svarp-website payment webhook")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")

    try:
        payload = json.loads(body_bytes)
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON body")

    event = payload.get("event")
    data = payload.get("data", {})
    razorpay_order_id = data.get("razorpay_order_id")

    if event == "payment.success" and razorpay_order_id:
        logger.info(f"Membership/Donation payment.success webhook received for order_id={razorpay_order_id}")
        
        # Check membership transaction
        transaction = db.query(models.Transaction).filter(
            models.Transaction.payment_id == razorpay_order_id
        ).first()
        
        if transaction and transaction.status != "success":
            crud.update_transaction_status(db, transaction.id, "success")
            
        # Check donation
        donation = db.query(models.Donation).filter(
            models.Donation.payment_id == razorpay_order_id
        ).first()
        
        if donation and donation.payment_status != "completed":
            donation.payment_status = "completed"
            db.commit()

    return {"status": "success"}
