"""Approvals router — strategy promotion/retirement approval workflow."""
from __future__ import annotations

import json
import sys
import os
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from db import get_session
from db.models import ApprovalRequest, Strategy
from mcp_servers.portfolio_server import promote_strategy, retire_strategy
from api.schemas import ApprovalRequestOut, ApprovalAction

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.get("", response_model=list[ApprovalRequestOut])
async def list_approvals(status: str = "pending"):
    """Return approval requests filtered by status, with strategy name joined."""
    session = get_session()
    try:
        rows = (
            session.query(ApprovalRequest, Strategy.name)
            .outerjoin(Strategy, ApprovalRequest.strategy_id == Strategy.id)
            .filter(ApprovalRequest.status == status)
            .order_by(ApprovalRequest.created_at.desc())
            .all()
        )
        results = []
        for req, strategy_name in rows:
            context = req.context_json if req.context_json else None
            results.append(
                ApprovalRequestOut(
                    id=req.id,
                    action_type=req.action_type,
                    strategy_id=req.strategy_id,
                    strategy_name=strategy_name,
                    from_stage=req.from_stage,
                    to_stage=req.to_stage,
                    context_json=context,
                    status=req.status,
                    created_at=req.created_at.isoformat() if req.created_at else None,
                    resolved_at=req.resolved_at.isoformat() if req.resolved_at else None,
                    resolved_by=req.resolved_by,
                )
            )
        return results
    finally:
        session.close()


@router.post("/{approval_id}/resolve")
async def resolve_approval(approval_id: int, body: ApprovalAction):
    """Approve or reject an approval request."""
    if body.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action must be 'approve' or 'reject'")

    session = get_session()
    try:
        req = session.query(ApprovalRequest).filter(ApprovalRequest.id == approval_id).first()
        if not req:
            raise HTTPException(status_code=404, detail="Approval request not found")
        if req.status != "pending":
            raise HTTPException(status_code=409, detail=f"Request already {req.status}")

        result = {"approval_id": approval_id, "action": body.action}

        if body.action == "approve":
            # Execute the requested action
            if req.action_type == "promote":
                promote_result = await promote_strategy(
                    strategy_id=req.strategy_id,
                    to_stage=req.to_stage,
                    human_approved=True,
                )
                result["promote_result"] = promote_result
            elif req.action_type == "retire":
                retire_result = await retire_strategy(
                    strategy_id=req.strategy_id,
                    reason="Approved via GUI",
                )
                result["retire_result"] = retire_result

            req.status = "approved"
        else:
            req.status = "rejected"

        req.resolved_at = datetime.now(timezone.utc)
        req.resolved_by = "gui"
        session.commit()

        result["status"] = req.status
        return result
    finally:
        session.close()
