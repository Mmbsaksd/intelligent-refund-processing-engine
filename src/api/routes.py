"""Central API v1 router registration for the Intelligent Refund Processing Engine."""
from fastapi import APIRouter

from endpoints import (
    approvals,
    audit,
    auth,
    dashboard,
    evidence,
    orchestration,
    payments,
    policy_knowledge,
    refunds,
    users,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router, tags=["auth"])
api_router.include_router(dashboard.router)
api_router.include_router(payments.router, tags=["payments"])
api_router.include_router(evidence.router, tags=["evidence"])
api_router.include_router(refunds.router, tags=["refunds"])
api_router.include_router(approvals.router, tags=["approvals"])
api_router.include_router(audit.router)
api_router.include_router(users.router)
api_router.include_router(policy_knowledge.router)
api_router.include_router(orchestration.router)
