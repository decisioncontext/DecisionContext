from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from test_accounts_and_concurrent_edits import team  # noqa: F401  (fixture; also sets the environment)

from app.core.recurrence import next_occurrence, occurrences

UTC = timezone.utc


def test_series_keeps_local_time_when_clocks_change():
    start = datetime(2027, 3, 22, 8, 0, tzinfo=UTC)  # Monday 09:00 in Berlin
    got = occurrences(start, start + timedelta(hours=1), "Europe/Berlin", "weekly", start, start + timedelta(days=8))
    assert [s.hour for s, _ in got] == [8, 7]


def test_other_rules():
    start = datetime(2027, 1, 29, 10, 0, tzinfo=UTC)  # Friday
    end = start + timedelta(minutes=30)

    def days(rule, first=start, n=62):
        got = occurrences(first, first + timedelta(minutes=30), "UTC", rule, first, first + timedelta(days=n))
        return [s.strftime("%m-%d") for s, _ in got]

    assert days("weekdays", n=5) == ["01-29", "02-01", "02-02"]
    assert days("biweekly", n=30) == ["01-29", "02-12", "02-26"]
    assert days("none") == ["01-29"]
    assert days("monthly", datetime(2027, 1, 31, 10, tzinfo=UTC), 125) == ["01-31", "03-31", "05-31"]
    assert next_occurrence(start, end, "UTC", "daily", datetime(2031, 5, 5, 12, tzinfo=UTC))[0] == datetime(2031, 5, 6, 10, tzinfo=UTC)
    assert next_occurrence(start, end, "nonsense", "none", datetime(2031, 5, 5, tzinfo=UTC))[0] == start


@pytest.mark.asyncio
async def test_a_series_survives_its_calls_and_clashes_later(team):  # noqa: F811
    owner, ids = team["owner"], team["ids"]
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    async def make(title, start, **kw):
        body = {"title": title, "starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=1)).isoformat()}
        r = await owner.post("/api/meetings", json={**body, "attendee_ids": [ids["member"]], **kw})
        assert r.status_code == 201, r.text
        return r.json()

    weekly = await make("Weekly", now - timedelta(days=13), recurrence_rule="weekly")
    assert weekly["next_starts_at"].startswith((now + timedelta(days=1)).strftime("%Y-%m-%dT%H"))
    await make("One-off", now + timedelta(days=8))
    listed = {m["title"]: m for m in (await owner.get("/api/meetings")).json()}
    assert listed["Weekly"]["has_conflict"] and listed["One-off"]["has_conflict"]

    room = (await owner.post(f"/api/meetings/{weekly['id']}/join")).json()
    assert (await owner.post(f"/api/live-rooms/{room['id']}/end", json={})).status_code == 200
    after = (await owner.get(f"/api/meetings/{weekly['id']}")).json()
    assert after["status"] == "scheduled" and after["live_room_id"] is None


@pytest.mark.asyncio
async def test_private_work_and_meetings(team):  # noqa: F811
    owner, contractor, ids = team["owner"], team["contractor"], team["ids"]
    node = (await owner.post("/api/nodes", json={"title": "Merger"})).json()
    when = {"starts_at": "2030-01-01T10:00:00Z", "ends_at": "2030-01-01T11:00:00Z"}
    body = {"title": "Sync", **when, "work_node_id": node["id"], "attendee_ids": [ids["contractor"]]}
    assert (await owner.post("/api/meetings", json=body)).status_code == 201
    # Access removed later: the invitation stays, the work node's name does not
    await owner.patch(f"/api/nodes/{node['id']}", json={"access_policy": {"min_clearance": 4}})
    seen = await contractor.get("/api/meetings")
    assert "Sync" in seen.text and "Merger" not in seen.text and node["id"] not in seen.text
    refused = await owner.post("/api/meetings", json=body)
    assert refused.status_code == 400 and "cannot open" in refused.json()["detail"]


@pytest.mark.asyncio
async def test_people_are_told_about_changes_and_cancellation(team, monkeypatch):  # noqa: F811
    from app.routers import meetings

    sent = []
    monkeypatch.setattr(meetings, "_send_ics_email_sync", lambda *a: sent.append(a))
    owner = team["owner"]
    await owner.patch("/api/settings", json={"smtp_host": "smtp.example.com", "smtp_from": "hi@example.com"})
    body = {
        "title": "Client call", "starts_at": "2030-01-01T10:00:00Z", "ends_at": "2030-01-01T11:00:00Z",
        "timezone": "Europe/Berlin", "recurrence_rule": "weekly",
        "external_emails": ["buyer@client.example"], "attendee_ids": [team["ids"]["member"]], "send_invites": True,
    }  # fmt: skip
    m = (await owner.post("/api/meetings", json=body)).json()
    await team["member"].post(f"/api/meetings/{m['id']}/rsvp", json={"rsvp": "accepted"})
    moved = await owner.patch(
        f"/api/meetings/{m['id']}", json={"starts_at": "2030-01-01T12:00:00Z", "ends_at": "2030-01-01T13:00:00Z"}
    )
    assert {a["rsvp"] for a in moved.json()["attendees"]} == {"accepted", "pending"}
    assert (await owner.delete(f"/api/meetings/{m['id']}")).status_code == 200
    assert [a[6] for a in sent] == ["Invitation: Client call", "Updated: Client call", "Cancelled: Client call"]
    assert all("buyer@client.example" in a[5] for a in sent)
    assert "DTSTART;TZID=Europe/Berlin:20300101T110000" in sent[0][8] and "BEGIN:DAYLIGHT" in sent[0][8]
    assert "METHOD:CANCEL" in sent[2][8]
    assert all(len(line.encode()) <= 75 for line in sent[0][8].split("\r\n"))
