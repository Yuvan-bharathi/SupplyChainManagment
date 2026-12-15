"""Aggregates all v1 routers into a single router mounted at /api/v1."""

from fastapi import APIRouter

from src.api_v1 import documents, events, insights, intake, ops, orders, proposals, views, workflows

api_v1_router = APIRouter()
for _module in (views, orders, proposals, intake, workflows, documents, insights, events, ops):
    api_v1_router.include_router(_module.router)
