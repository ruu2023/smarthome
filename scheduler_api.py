import os
import urllib.parse
import urllib.request
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from apscheduler.jobstores.base import ConflictingIdError
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from flask import Blueprint, jsonify, request
from sqlalchemy.engine import make_url


TIMEZONE = ZoneInfo(os.environ.get("SCHEDULER_TIMEZONE", "Asia/Tokyo"))
ACTION_PATHS = {
    "light_on": "/light/on",
    "light_off": "/light/off",
    "light_brightness": "/light/brightness",
    "light_temperature": "/light/temperature",
    "aircon_on": "/aircon/on",
    "aircon_off": "/aircon/off",
    "aircon_heat24": "/aircon/heat24",
}
VALUE_ACTIONS = {"light_brightness", "light_temperature"}


def execute_scheduled_action(action, value=None):
    """Execute a whitelisted action through the app's existing HTTP API."""
    path = ACTION_PATHS[action]
    body = urllib.parse.urlencode({"value": value}).encode() if value is not None else b""
    req = urllib.request.Request(
        f"http://127.0.0.1:4567{path}",
        data=body,
        method="POST",
        headers={"X-Secret-Token": os.environ.get("SMARTHOME_TOKEN", "")},
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        if not 200 <= response.status < 300:
            raise RuntimeError(f"Scheduled action returned HTTP {response.status}")


def create_scheduler(database_url=None):
    database_url = database_url or os.environ.get(
        "SCHEDULER_DATABASE_URL", "sqlite:////data/schedules.sqlite"
    )
    parsed_url = make_url(database_url)
    if parsed_url.drivername == "sqlite" and parsed_url.database not in (None, ":memory:"):
        os.makedirs(os.path.dirname(os.path.abspath(parsed_url.database)), exist_ok=True)
    scheduler = BackgroundScheduler(
        jobstores={"default": SQLAlchemyJobStore(url=database_url)},
        timezone=TIMEZONE,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 60},
    )
    scheduler.start()
    return scheduler


def _parse_trigger(data):
    run_at = data.get("run_at")
    cron = data.get("cron")
    if bool(run_at) == bool(cron):
        raise ValueError("run_at または cron のどちらか一方を指定してください")

    if run_at:
        parsed = datetime.fromisoformat(str(run_at).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=TIMEZONE)
        if parsed <= datetime.now(TIMEZONE):
            raise ValueError("run_at は未来の日時を指定してください")
        return DateTrigger(run_date=parsed)

    return CronTrigger.from_crontab(str(cron), timezone=TIMEZONE)


def _validate_action(data):
    action = data.get("action")
    if action not in ACTION_PATHS:
        raise ValueError(f"action は次から指定してください: {', '.join(ACTION_PATHS)}")

    value = data.get("value")
    if action in VALUE_ACTIONS:
        if isinstance(value, bool):
            raise ValueError("value は1から100の整数で指定してください")
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise ValueError("value は1から100の整数で指定してください") from None
        if not 1 <= value <= 100:
            raise ValueError("value は1から100の整数で指定してください")
    elif value is not None:
        raise ValueError(f"{action} に value は指定できません")
    return action, value


def _serialize_job(job):
    return {
        "id": job.id,
        "action": job.args[0],
        "value": job.args[1],
        "trigger": str(job.trigger),
        "next_run_at": job.next_run_time.isoformat() if job.next_run_time else None,
    }


def register_scheduler_api(app, scheduler):
    api = Blueprint("scheduler_api", __name__)

    @api.get("/schedules")
    def list_schedules():
        return jsonify([_serialize_job(job) for job in scheduler.get_jobs()])

    @api.post("/schedules")
    def create_schedule():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return {"error": "JSONオブジェクトを指定してください"}, 400
        try:
            action, value = _validate_action(data)
            trigger = _parse_trigger(data)
            job_id = str(data.get("id") or uuid4())
            job = scheduler.add_job(
                execute_scheduled_action,
                trigger=trigger,
                id=job_id,
                name=action,
                args=[action, value],
            )
            return _serialize_job(job), 201
        except ConflictingIdError:
            return {"error": "同じidのスケジュールが既に存在します"}, 409
        except ValueError as exc:
            return {"error": str(exc)}, 400

    @api.delete("/schedules/<job_id>")
    def delete_schedule(job_id):
        if scheduler.get_job(job_id) is None:
            return {"error": "スケジュールが見つかりません"}, 404
        scheduler.remove_job(job_id)
        return "", 204

    app.register_blueprint(api)
