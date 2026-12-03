"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.case import CaseService
from app.services.category import CategoryService
from app.services.annotation import AnnotationService
from app.services.model import ModelService
from app.services.prediction import PredictionService
from app.services.confidence import ConfidenceService
from app.services.review import ReviewService
from app.services.feedback import FeedbackService
from app.services.metric import MetricService
from app.services.settlement import SettlementService
from app.services.entity import EntityService
from app.services.keyword import KeywordService
from app.services.batch import BatchService
from app.services.source import SourceService
from app.services.export import ExportService
from app.services.audit import AuditService
from app.services.threshold import ThresholdService
from app.services.retrain import RetrainService
from app.services.comparison import ComparisonService
from app.services.tag import TagService
from app.services.overdue import OverdueService

SERVICES: dict[str, BaseModuleService] = {
    "case": CaseService(),
    "category": CategoryService(),
    "annotation": AnnotationService(),
    "model": ModelService(),
    "prediction": PredictionService(),
    "confidence": ConfidenceService(),
    "review": ReviewService(),
    "feedback": FeedbackService(),
    "metric": MetricService(),
    "settlement": SettlementService(),
    "entity": EntityService(),
    "keyword": KeywordService(),
    "batch": BatchService(),
    "source": SourceService(),
    "export": ExportService(),
    "audit": AuditService(),
    "threshold": ThresholdService(),
    "retrain": RetrainService(),
    "comparison": ComparisonService(),
    "tag": TagService(),
    "overdue": OverdueService(),
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
