"""Celery 应用与 beat 计划。

broker/result backend 均取 ``FSR_REDIS_URL``（默认 ``redis://redis:6379/0``）。
任务账本、投递账本与 outbox 存在数据库；Redis 只承担消息传递，丢失后可由 beat /
API 重新入队（DB 中未完成状态仍保留）。
"""

from __future__ import annotations

import os

from celery import Celery
from celery.schedules import crontab
from kombu import Queue

REDIS_URL = os.getenv("FSR_REDIS_URL") or "redis://redis:6379/0"
TIMEZONE = os.getenv("FSR_TIMEZONE") or "Asia/Shanghai"

QUEUES = ("default", "polling", "analysis", "delivery", "reports")

celery_app = Celery(
    "fsr",
    broker=REDIS_URL,
    backend=REDIS_URL,
    include=["workers.tasks"],
)

celery_app.conf.update(
    task_default_queue="default",
    task_queues=tuple(Queue(name) for name in QUEUES),
    task_routes={
        "workers.tasks.poll_source": {"queue": "polling"},
        "workers.tasks.dispatch_polling": {"queue": "polling"},
        "workers.tasks.analyze_event": {"queue": "analysis"},
        "workers.tasks.evaluate_rules": {"queue": "delivery"},
        "workers.tasks.deliver_pending": {"queue": "delivery"},
        "workers.tasks.generate_reports": {"queue": "reports"},
        "workers.tasks.maintenance": {"queue": "default"},
        "workers.tasks.run_restore_drill": {"queue": "default"},
    },
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone=TIMEZONE,
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    broker_connection_retry_on_startup=True,
    task_soft_time_limit=int(os.getenv("FSR_TASK_SOFT_TIME_LIMIT", "300")),
    task_time_limit=int(os.getenv("FSR_TASK_TIME_LIMIT", "360")),
    result_expires=int(os.getenv("FSR_RESULT_EXPIRES", "3600")),
    beat_schedule={
        # 每 60 秒挑选到期来源入队；单源去重由 PollRun.run_key 与租约保证。
        "fsr-dispatch-polling": {
            "task": "workers.tasks.dispatch_polling",
            "schedule": float(os.getenv("FSR_POLL_DISPATCH_INTERVAL", "60")),
        },
        # 规则评估与投递重试相互独立；重复消费依赖唯一约束与账本状态。
        "fsr-evaluate-rules": {
            "task": "workers.tasks.evaluate_rules",
            "schedule": float(os.getenv("FSR_RULE_EVAL_INTERVAL", "60")),
        },
        "fsr-deliver-pending": {
            "task": "workers.tasks.deliver_pending",
            "schedule": float(os.getenv("FSR_DELIVERY_INTERVAL", "30")),
        },
        # 报告定时计划同周期防重；只生成草稿，不审批、不外发。
        "fsr-generate-reports": {
            "task": "workers.tasks.generate_reports",
            "schedule": float(os.getenv("FSR_REPORT_INTERVAL", "300")),
        },
        # 清理过期会话/幂等键/浏览历史等；不删审计、原文与报告。
        "fsr-maintenance": {
            "task": "workers.tasks.maintenance",
            "schedule": crontab(hour=3, minute=30),
        },
        # 每月 1 日 04:10 记录一次恢复演练清单（仅记录，不覆盖数据）。
        "fsr-restore-drill": {
            "task": "workers.tasks.run_restore_drill",
            "schedule": crontab(day_of_month=1, hour=4, minute=10),
        },
    },
)

# Celery CLI（-A workers.celery_app）优先查找模块的 ``app`` 属性；显式别名避免依赖属性扫描。
app = celery_app
