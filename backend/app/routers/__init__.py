"""业务路由汇总：专用结算路由先注册，通用资源路由按模块 key 分派。"""
from __future__ import annotations

from app.routers import resource, settlement

# settlement 必须在 resource 之前：/api/settlement/board 等多段路径要先命中专用路由，
# 否则会被通用的 /api/{module}/{entry_id}（entry_id 为 int）抢先匹配。
ROUTERS = [settlement, resource]
