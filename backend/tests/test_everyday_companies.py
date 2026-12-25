"""Companies that do not talk like engineers: food, health, design. No AI key, so the word rules do the work."""
from __future__ import annotations

import time

import pytest

from app.agents.synthesizer import should_synthesize
from app.core.cues import assigns_work, named_person, replaced_line, sounds_like_work, takes_on_work
from tests.test_decision_capture import api, found, join, server, suggestions, waiting  # noqa: F401


@pytest.mark.parametrize("text", [
    "We decided to launch in April", "Let's go with the blue packaging", "We're going with Shopify instead of WooCommerce",
    "We will not offer refunds after 30 days", "The client approved the second logo", "We are dropping the family box",
    "New delivery day is Friday because the van is free", "Price goes up to 24 euros from May",
    "Let's postpone the pilot until the clinic signs", "From now on every quote needs two signatures",
    "Wir haben entschieden, im April zu starten", "Nous avons décidé de changer de fournisseur",
    "Hemos decidido abrir los lunes", "Tighten the latency target to 60ms",
])
def test_everyday_decisions_are_noticed(text: str):
    assert should_synthesize(text)


@pytest.mark.parametrize("text", [
    "Good morning everyone", "I had lunch at the new place today", "The security guard let me in",
    "lol the deploy song is stuck in my head", "Is the budget file still in the old folder?", "Thanks, that looks great",
])
def test_small_talk_is_not(text: str):
    assert not should_synthesize(text) and not assigns_work(text)


def test_work_is_told_apart_from_a_decision():
    assert assigns_work("Kai will call the printer about the labels tomorrow")
    assert assigns_work("I'll send the quote by Friday") and not assigns_work("I'll check")
    assert not assigns_work("It will rain tomorrow") and not assigns_work("Nora will be late")
    assert not sounds_like_work("We will not offer refunds after 30 days")
    assert takes_on_work("Ben, can you write the consent text?") and not takes_on_work("We will use the big room")


def test_the_named_person_gets_it_unless_two_share_the_name():
    people = [("1", "kai", "Kai Ops"), ("2", "sam", "Sam Web"), ("3", "sam-2", "Sam Brand")]
    assert named_person("Kai will call the printer", people, "2") == "1"
    assert named_person("I'll call the printer", people, "2") == "2"
    assert named_person("Sam will call", people) is None and named_person("@sam-2 please call", people) == "3"
    assert named_person("The printer is broken", people, "2") is None


DOCUMENT = """# Shop
- We agreed to send reminders 24 hours ahead because clinics need time
- Keep phone numbers out of logs (why: They are health data.)
- Deliver bread on Tuesday
- We're going with plastic boxes
- Price of the small box is 20 euros
- Price of the large box is 30 euros
"""


@pytest.mark.parametrize("new,old", [
    ("We decided to send reminders 48 hours ahead because patients asked", "reminders 24 hours"),
    ("We're going with cardboard boxes instead of plastic", "plastic boxes"),
    ("Deliver bread on Friday", "bread on Tuesday"),
    ("Price of the large box is 34 euros", "large box is 30"),
    ("Price of the medium box is 25 euros", None), ("Keep emails out of logs", None),
    ("Deliver flour on Friday", None), ("Deliver bread on Tuesday", None), ("Price goes up to 24 euros", None),
])
def test_only_the_same_rule_is_replaced(new: str, old: str | None):
    line = replaced_line(f"- {new}", DOCUMENT)
    assert (line is None) if old is None else (line is not None and old in line)


CODEBASE = """# Webhooks
- Deliveries are tried at most 5 times with growing pauses
- 4xx answers are not retried, except 429 (why: They are the customer's own bug.)
- Messages are signed with HMAC-SHA256 (why: Customers know it from Stripe.)
- Use Redis for the job queue (why: We already run it.)
- Access tokens live 15 minutes
- Refresh tokens live 30 days
"""


@pytest.mark.parametrize("new,old", [
    ("Deliveries are tried 8 times instead of 5", "at most 5 times"),
    ("Delivery attempts for deliveries are raised from 5 to 8 (why: Long outages.)", "at most 5 times"),
    ("The job queue moves from Redis to Postgres", "Use Redis"),
    ("Messages are signed with Ed25519 instead of HMAC-SHA256", "HMAC-SHA256"),
    ("Access tokens live 60 minutes", "tokens live 15"),
    ("Admin access tokens live 5 minutes", None), ("Access tokens for admins live 5 minutes", None),
    ("Refresh tokens are rotated on every use", None), ("Customers can choose their own retry times", None),
    ("Exports go from the database to a file", None), ("The cache moves from Redis to memory", None),
])
def test_a_changed_technical_decision_replaces_the_right_one(new: str, old: str | None):
    line = replaced_line(f"- {new}", CODEBASE)
    assert (line is None) if old is None else (line is not None and old in line)


def until(check, seconds: float = 8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.1)
    raise AssertionError("did not happen in time")


def test_a_changed_decision_replaces_the_old_one(server: str):  # noqa: F811
    boss = found(server, "Clinic Flow", "Ada Founder")
    kai = join(server, boss, "Kai Ops", 2)
    kai_id = api(server, "GET", "/api/workspace", kai)["current_actor"]["id"]
    node = api(server, "POST", "/api/nodes", boss, {"title": "Reminders", "living_spec": "# Reminders\n\nText patients.\n"})["id"]

    def say(text: str) -> None:
        api(server, "POST", f"/api/nodes/{node}/stream", boss, {"content": text})

    for hours, extra in ((24, ""), (48, " instead of 24 hours")):
        say(f"We decided on reminders {hours} hours ahead{extra} because people asked")
        found_now = until(lambda h=hours: [m for t, m in suggestions(server, boss).items() if f"{h} hours" in t])
        api(server, "POST", f"/api/focus-feed/mutations/{found_now[0]['id']}/approve", boss, {})
    assert "This replaces:" in found_now[0]["rationale"] and "24 hours ahead" in found_now[0]["rationale"]
    text = api(server, "GET", f"/api/nodes/{node}", boss)["node"]["living_spec"]
    assert "48 hours ahead" in text and "reminders 24 hours" not in text

    say("Kai will call the printer about the product labels tomorrow")
    [task] = until(lambda: [t for i in waiting(server, boss) for t in i["proposed_tasks"]])
    assert task["assignee_id"] == kai_id and task["risk_level"] != "high"


def test_an_email_that_fits_no_project_waits_for_an_admin(server: str):  # noqa: F811
    boss = found(server, "Crumb Box", "Nora Owner")
    lena = join(server, boss, "Lena Design", 1)
    box = api(server, "POST", "/api/nodes", boss, {
        "title": "Autumn bread box", "living_spec": "# Autumn bread box\n\nBread from local mills.\n", "access_policy": {"min_clearance": 1}})["id"]
    api(server, "POST", "/api/nodes", boss, {
        "title": "Investor round", "living_spec": "# Investor round\n\nRaising money.\n", "access_policy": {"min_clearance": 3}})

    def mail(subject: str, body: str) -> dict:
        return api(server, "POST", "/api/bridge/inbound", boss, {"external_from": "x@example.org", "subject": subject, "raw_body": body})

    assert mail("Flour delivery", "The bread and flour delivery moves to Tuesday.")["routed_node"]["id"] == box
    lost = mail("Win a cruise", "Click here to win a holiday on a ship")
    assert lost["routed_node"] is None and lost["bridge_message"]["status"] == "unmatched"
    message = lost["bridge_message"]["id"]
    assert [m["id"] for m in api(server, "GET", "/api/bridge/messages?unmatched=true", boss)] == [message]
    assert message not in [m["id"] for m in api(server, "GET", "/api/bridge/messages", lena)]
    route = f"/api/bridge/messages/{message}/route"
    assert api(server, "POST", route, lena, {"work_node_id": box}, ok=False) == 403
    assert api(server, "POST", route, boss, {"work_node_id": box})["routed_work_node_id"] == box
    assert api(server, "POST", route, boss, {"work_node_id": box}, ok=False) == 409
    assert api(server, "GET", "/api/bridge/messages?unmatched=true", boss) == []


@pytest.mark.parametrize("heading", ["## Decisions", "# Decisions", "### Key decisions:", "## Decision log"])
def test_a_decision_joins_the_section_the_team_already_has(heading: str):
    from app.core.diffing import apply_spec_section_patch

    doc = f"# Shop\n\nSell boats.\n\n{heading}\n\n- Ship in the EU\n\n## Budget\n\n- 500 euros\n"
    new = apply_spec_section_patch(doc, "## Decisions & Updates", ["- Use Stripe"])
    assert "Decisions & Updates" not in new and "- Ship in the EU\n- Use Stripe\n\n## Budget" in new
    own = doc + "\n## Decisions & Updates\n- Old\n"
    assert apply_spec_section_patch(own, "## Decisions & Updates", ["- Use Stripe"]).endswith("- Old\n- Use Stripe\n")
    assert "## Decisions & Updates\n- Use Stripe" in apply_spec_section_patch("# Shop\n", "## Decisions & Updates", ["- Use Stripe"])


def test_search_puts_the_decision_you_mean_first(server: str):  # noqa: F811
    owner = found(server, "Paper Boats", "Ana")
    node = api(server, "POST", "/api/nodes", owner, {"title": "Online shop", "living_spec": "# Online shop\n"})["id"]
    agent = api(server, "POST", "/api/device-agents", owner, {
        "name": "Laptop", "client_type": "claude_code", "clearance_level": 2, "scopes": ["read", "propose"]})["api_key"]
    for decision, reason in [("Free shipping above 30 euros", "Customers asked."), ("Use Stripe for payments", "It handles tax.")]:
        api(server, "POST", "/mcp", agent, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "record_decisions", "arguments": {"node_id": node, "decisions": [{"decision": decision, "reason": reason}]}}})
        for mutation in suggestions(server, owner).values():
            api(server, "POST", f"/api/focus-feed/mutations/{mutation['id']}/approve", owner, {})
    hits = [h["title"] for h in api(server, "GET", "/api/search/decisions?q=free%20shipping", owner)]
    assert "Free shipping" in hits[0]  # newer, and next to it in the document, but not about it
    assert len(hits) == 2 and "Stripe" in hits[1]
