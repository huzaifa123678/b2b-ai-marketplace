"""Aggregate API v1 router."""

from fastapi import APIRouter

from app.api.v1 import admin, auth, buyer, health, supplier

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(buyer.router)
api_router.include_router(supplier.router)
api_router.include_router(admin.router)
