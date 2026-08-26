from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask

from scheduler_api import create_scheduler, register_scheduler_api


@pytest.fixture()
def scheduler():
    instance = BackgroundScheduler(timezone="Asia/Tokyo")
    instance.start(paused=True)
    yield instance
    instance.shutdown()


@pytest.fixture()
def client(scheduler):
    app = Flask(__name__)
    app.testing = True
    register_scheduler_api(app, scheduler)
    return app.test_client()


def test_create_list_and_delete_date_schedule(client):
    run_at = datetime.now(ZoneInfo("Asia/Tokyo")) + timedelta(hours=1)
    response = client.post(
        "/schedules",
        json={"id": "morning-light", "action": "light_on", "run_at": run_at.isoformat()},
    )
    assert response.status_code == 201
    assert response.get_json()["id"] == "morning-light"

    schedules = client.get("/schedules").get_json()
    assert schedules[0]["action"] == "light_on"
    assert schedules[0]["value"] is None

    assert client.delete("/schedules/morning-light").status_code == 204
    assert client.get("/schedules").get_json() == []


def test_create_cron_schedule_with_value(client):
    response = client.post(
        "/schedules",
        json={"action": "light_brightness", "value": 35, "cron": "0 7 * * *"},
    )
    assert response.status_code == 201
    assert response.get_json()["value"] == 35
    assert "hour='7'" in response.get_json()["trigger"]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"action": "unknown", "cron": "0 7 * * *"},
        {"action": "light_on", "cron": "0 7 * * *", "run_at": "2030-01-01T00:00:00+09:00"},
        {"action": "light_brightness", "value": 101, "cron": "0 7 * * *"},
        {"action": "aircon_on", "value": 1, "cron": "0 7 * * *"},
    ],
)
def test_reject_invalid_schedule(client, payload):
    assert client.post("/schedules", json=payload).status_code == 400


def test_missing_schedule_returns_404(client):
    assert client.delete("/schedules/not-found").status_code == 404


def test_reject_duplicate_id_and_non_object_json(client):
    payload = {"id": "duplicate", "action": "light_off", "cron": "0 23 * * *"}
    assert client.post("/schedules", json=payload).status_code == 201
    assert client.post("/schedules", json=payload).status_code == 409
    assert client.post("/schedules", json=[]).status_code == 400


def test_create_scheduler_creates_sqlite_parent_directory(tmp_path):
    database = tmp_path / "nested" / "schedules.sqlite"
    instance = create_scheduler(f"sqlite:///{database}")
    try:
        assert database.parent.is_dir()
    finally:
        instance.shutdown()
