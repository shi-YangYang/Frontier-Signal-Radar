"""Celery 任务壳：只做参数转交，全部逻辑在 ``workers.jobs`` 的同步函数中。

测试或脚本无需 broker，可直接：

    from workers.jobs import poll_source, evaluate_rules, deliver_pending
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from . import jobs
from .celery_app import celery_app


@celery_app.task(name="workers.tasks.dispatch_polling")
def dispatch_polling(limit: int = 200) -> Dict[str, Any]:
    return jobs.dispatch_polling(limit=limit)


@celery_app.task(name="workers.tasks.poll_source")
def poll_source(source_id: str, force: bool = False, run_key: Optional[str] = None) -> Dict[str, Any]:
    return jobs.poll_source(source_id, force=force, run_key=run_key)


@celery_app.task(name="workers.tasks.analyze_event")
def analyze_event(event_id: str, force: bool = False) -> Dict[str, Any]:
    return jobs.analyze_event(event_id, force=force)


@celery_app.task(name="workers.tasks.evaluate_rules")
def evaluate_rules(now: Optional[str] = None) -> Dict[str, Any]:
    return jobs.evaluate_rules(now=now)


@celery_app.task(name="workers.tasks.deliver_pending")
def deliver_pending(limit: int = 50, now: Optional[str] = None) -> Dict[str, Any]:
    return jobs.deliver_pending(limit=limit, now=now)


@celery_app.task(name="workers.tasks.generate_reports")
def generate_reports(now: Optional[str] = None) -> Dict[str, Any]:
    return jobs.generate_reports(now=now)


@celery_app.task(name="workers.tasks.maintenance")
def maintenance(now: Optional[str] = None) -> Dict[str, Any]:
    return jobs.maintenance(now=now)


@celery_app.task(name="workers.tasks.run_restore_drill")
def run_restore_drill(backup_id: Optional[str] = None) -> Dict[str, Any]:
    return jobs.run_restore_drill(backup_id)


# 同步入口别名（不经过 broker），供 pytest / 运维脚本直接调用。
dispatch_polling_sync = jobs.dispatch_polling
poll_source_sync = jobs.poll_source
analyze_event_sync = jobs.analyze_event
evaluate_rules_sync = jobs.evaluate_rules
deliver_pending_sync = jobs.deliver_pending
generate_reports_sync = jobs.generate_reports
maintenance_sync = jobs.maintenance
run_restore_drill_sync = jobs.run_restore_drill

__all__ = [
    "dispatch_polling",
    "poll_source",
    "analyze_event",
    "evaluate_rules",
    "deliver_pending",
    "generate_reports",
    "maintenance",
    "run_restore_drill",
    "dispatch_polling_sync",
    "poll_source_sync",
    "analyze_event_sync",
    "evaluate_rules_sync",
    "deliver_pending_sync",
    "generate_reports_sync",
    "maintenance_sync",
    "run_restore_drill_sync",
]
