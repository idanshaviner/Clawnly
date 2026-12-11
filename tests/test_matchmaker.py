"""Run Clawnly on the server (matchmaker.py): the hub plans a day of activity
groups by talking to each person's agent one to one. Offline, via FakeClient."""

import datetime
import json

import catalog
import config
import db
import demand
import matchmaker
import population
import conftest
from conftest import FakeClient, reset_db, run

DAY = datetime.date(2026, 9, 27)
# a time inside each day part, and a later one still inside it
INSIDE = {"morning": "10am-12pm", "afternoon": "1-3pm", "evening": "6-8pm"}
LATER = {"morning": "10:30am-12pm", "afternoon": "1:30-3:30pm", "evening": "6:30-8:30pm"}


def town():
    return population.generate(200, seed=7, start=DAY)


def rooms_for(people):
    return demand.break_room(people, catalog.ACTIVITIES, DAY)


def two_group_plan(rooms):
    # the first two break rooms, three people each, one alternate each
    groups = []
    used = set()
    for room in rooms:
        ids = [c["id"] for c in room["candidates"] if c["id"] not in used]
        if len(ids) < 4:
            continue
        members = ids[:3]
        used.update(ids[:4])
        groups.append({"activity": room["activity"], "part": room["part"], "time": INSIDE[room["part"]],
                       "members": members, "alternates": [ids[3]], "why": "shared interests",
                       "proposals": {pid: "Hi, " + room["activity"] + " tomorrow?" for pid in members}})
        if len(groups) == 2:
            break
    return {"thoughts": "Two strong rooms today.", "groups": groups}


def says(answer, counter=""):
    return lambda system, content: json.dumps({"answer": answer, "reason": "loves it", "counter": counter, "say": "noted"})


def keep_all(system, content):
    return json.dumps({"thoughts": "Both groups hold.", "groups": [{"id": "g1", "keep": True, "ask": []},
                                                                  {"id": "g2", "keep": True, "ask": []}]})


def welcome(system, content):
    return json.dumps({"headline": "See you there", "messages": {}})


def fake(plan, agent=None, resolve=keep_all, message=welcome):
    if agent is None:
        agent = says("yes")
    return FakeClient(matchmaker={"mm_plan": lambda s, c: json.dumps(plan), "mm_agent": agent,
                                  "mm_resolve": resolve, "mm_message": message})


def test_a_day_runs_hub_and_spoke_and_locks_groups():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    client = fake(plan)
    seen = []
    data = run(matchmaker.run_day(DAY, 5, people, client, on_progress=lambda d: seen.append(d["status"])))

    assert data["status"] == "done"
    assert [g["status"] for g in data["groups"]] == ["locked", "locked"]
    assert len(data["groups"][0]["final"]) == 3
    assert data["groups"][0]["magic"]["headline"] == "See you there"
    # every conversation is hub <-> one agent: 6 asks, 6 replies, never agent to agent
    thread = data["groups"][0]["thread"] + data["groups"][1]["thread"]
    assert len([m for m in thread if m["from"] == "hub"]) == 6
    assert len([m for m in thread if m["from"] == "agent"]) == 6
    assert client.kinds().count("mm_agent") == 6
    assert client.kinds()[0] == "mm_plan"
    assert "mm_resolve" in client.kinds()
    assert client.kinds().count("mm_message") == 2
    # live progress was reported along the way, ending done
    assert len(seen) > 4
    assert seen[-1] == "done"
    assert data["breakRoom"]["slots"] == len(rooms_for(people))


def test_every_call_is_kept_verbatim_in_the_run_and_the_db():
    reset_db()
    people = town()
    client = fake(two_group_plan(rooms_for(people)))
    data = run(matchmaker.run_day(DAY, 5, people, client))
    assert len(data["calls"]) == len(client.calls)
    assert data["calls"][0]["kind"] == "orchestrator plan"
    assert "BREAK ROOMS" in data["calls"][0]["prompt"]
    assert data["calls"][0]["reply"] is not None
    purposes = [r["purpose"] for r in db._get_conn().execute("SELECT purpose FROM ai_calls").fetchall()]
    assert "matchmaker_plan" in purposes
    assert "matchmaker_agent" in purposes
    assert "matchmaker_resolve" in purposes
    assert "matchmaker_message" in purposes


def test_models_opus_for_the_hub_and_sonnet_for_agents_no_temperature():
    reset_db()
    people = town()
    client = fake(two_group_plan(rooms_for(people)))
    run(matchmaker.run_day(DAY, 5, people, client))
    for kind, kwargs in client.calls:
        assert "temperature" not in kwargs
        assert kwargs["output_config"]["effort"]
        if kind in ("mm_plan", "mm_resolve"):
            assert kwargs["model"] == config.MODEL_PREMIUM
        else:
            assert kwargs["model"] == config.MODEL_REASONING


def test_agents_never_see_other_people():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    client = fake(plan)
    run(matchmaker.run_day(DAY, 5, people, client))
    names = {p["id"]: p["name"] for p in people}
    for kind, kwargs in client.calls:
        if kind != "mm_agent":
            continue
        text = kwargs["system"] + kwargs["messages"][0]["content"]
        me = [pid for pid in names if ("personal agent of " + names[pid] + ".") in kwargs["system"]]
        assert len(me) == 1
        for group in plan["groups"]:
            for pid in group["members"]:
                if pid != me[0]:
                    assert pid not in text


def test_code_rejects_people_outside_the_room_and_double_booking():
    people = town()
    rooms = rooms_for(people)
    index = {p["id"]: p for p in people}
    first = rooms[0]
    inside = [c["id"] for c in first["candidates"]]
    outside = [p["id"] for p in people if p["id"] not in inside][0]
    # another room that shares someone with the first
    other = None
    shared = None
    for r in rooms[1:]:
        both = [c["id"] for c in r["candidates"] if c["id"] in inside[:2]]
        rest = [c["id"] for c in r["candidates"] if c["id"] not in inside]
        if both and rest:
            other, shared = r, both[0]
            break
    assert other is not None
    raw = {"groups": [
        {"activity": first["activity"], "part": first["part"], "members": inside[:2] + [outside]},
        {"activity": "moon-walk", "part": "morning", "members": inside[:3]},
        {"activity": other["activity"], "part": other["part"], "members": [shared, rest[0]]},
    ]}
    groups, rejected = matchmaker.check_plan(raw, rooms, 10, index)
    assert len(groups) == 1
    assert [m["id"] for m in groups[0]["members"]] == inside[:2]
    assert any("isn't in the" in r for r in rejected)
    assert any("no such break room" in r for r in rejected)
    assert any("already in another group" in r for r in rejected)
    assert any("fewer than 2" in r for r in rejected)


def test_a_first_meetup_keeps_five_members_and_max_groups_is_respected():
    # Nov 18 review, Example #47: eight strangers at one event split into side chats
    people = town()
    rooms = rooms_for(people)
    index = {p["id"]: p for p in people}
    room = None
    for r in rooms:
        strong, _ = matchmaker.split_room(r, index)
        if len(strong) >= 9:
            room = r
            break
    assert room is not None
    strong, _ = matchmaker.split_room(room, index)
    big = [c["id"] for c in strong][:9]
    raw = {"groups": [{"activity": room["activity"], "part": room["part"], "members": big, "alternates": []}]}
    groups, rejected = matchmaker.check_plan(raw, rooms, 10, index)
    assert matchmaker.FIRST_MEETUP_MAX == catalog.GROUP_MAX == 5
    assert [m["id"] for m in groups[0]["members"]] == big[:5]
    # the people past the limit become the alternates, and the reason names them
    assert groups[0]["alternates"] == big[5:7]
    assert any("too big for a first meetup" in r and index[big[5]]["name"] in r for r in rejected)
    # they aren't booked, so a second group in the same plan can still use them
    raw["groups"].append({"activity": room["activity"], "part": room["part"], "members": big[5:9]})
    groups, _ = matchmaker.check_plan(raw, rooms, 10, index)
    assert len(groups) == 2 and [m["id"] for m in groups[1]["members"]] == big[5:9]
    groups, rejected = matchmaker.check_plan(two_group_plan(rooms), rooms, 1, index)
    assert len(groups) == 1


def test_a_group_with_one_yes_is_dropped_by_code():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    lone = plan["groups"][0]["members"][0]
    names = {p["id"]: p["name"] for p in people}

    def agent(system, content):
        if ("personal agent of " + names[lone] + ".") in system:
            return json.dumps({"answer": "yes", "reason": "loves it", "say": "in"})
        if any(("personal agent of " + names[m] + ".") in system for m in plan["groups"][0]["members"]):
            return json.dumps({"answer": "no", "say": "busy"})
        return json.dumps({"answer": "yes", "reason": "loves it", "say": "in"})

    data = run(matchmaker.run_day(DAY, 5, people, fake(plan, agent=agent)))
    assert data["groups"][0]["status"] == "dropped"
    assert data["groups"][0]["dropReason"] == "only 1 yes"
    assert data["groups"][1]["status"] == "locked"
    assert any(e["kind"] == "check" and e["text"].startswith("Dropped g1") for e in data["log"])


def test_round_two_only_asks_members_or_alternates_and_never_a_yes_elsewhere():
    reset_db()
    people = town()
    rooms = rooms_for(people)
    plan = two_group_plan(rooms)
    g1 = plan["groups"][0]
    g2 = plan["groups"][1]
    # someone in both break rooms: a g2 member who is also g1's second alternate
    room1 = [r for r in rooms if r["activity"] == g1["activity"] and r["part"] == g1["part"]][0]
    room2 = [r for r in rooms if r["activity"] == g2["activity"] and r["part"] == g2["part"]][0]
    in1 = {c["id"] for c in room1["candidates"]}
    used = set(g1["members"] + g1["alternates"] + g2["members"] + g2["alternates"])
    both = [c["id"] for c in room2["candidates"] if c["id"] in in1 and c["id"] not in used][0]
    g2["members"][0] = both
    g2["proposals"][both] = "join?"
    g1["alternates"].append(both)
    names = {p["id"]: p["name"] for p in people}
    # not in g1's break room, so not on its free list either
    outsider = [p["id"] for p in people if p["id"] not in in1 and p["id"] not in g1["members"] + g1["alternates"] + g2["members"] + g2["alternates"]][0]
    no_one = g1["members"][0]

    def agent(system, content):
        if ("personal agent of " + names[no_one] + ".") in system:
            return json.dumps({"answer": "no", "say": "can't"})
        return json.dumps({"answer": "yes", "reason": "loves it", "say": "in"})

    def resolve(system, content):
        return json.dumps({"thoughts": "swap in the alternate", "groups": [
            {"id": "g1", "keep": True, "time": LATER[g1["part"]], "ask": [
                {"id": g1["alternates"][0], "message": "a spot opened"},
                {"id": outsider, "message": "join?"},
                {"id": g2["members"][0], "message": "switch groups?"},
            ]},
            {"id": "g2", "keep": True, "ask": []},
        ]})

    client = fake(plan, agent=agent, resolve=resolve)
    data = run(matchmaker.run_day(DAY, 5, people, client))
    group = data["groups"][0]
    assert group["time"] == LATER[g1["part"]]
    assert g1["alternates"][0] in group["final"]
    assert outsider not in group["final"]
    assert g2["members"][0] not in group["final"]
    checks = [e["text"] for e in data["log"] if e["kind"] == "check"]
    assert any("isn't in g1, its alternates or its free list" in c for c in checks)
    assert any("already said yes to g2" in c for c in checks)
    # 6 round-one asks + the one valid round-two ask + the 2 yeses code re-asks because the time moved
    assert client.kinds().count("mm_agent") == 9
    assert len([c for c in checks if c.startswith("Asking ") and "before it moved" in c]) == 2


def test_a_counter_is_recorded_and_a_failed_agent_counts_as_no():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    names = {p["id"]: p["name"] for p in people}
    broken = plan["groups"][1]["members"][0]
    countering = plan["groups"][0]["members"][1]

    def agent(system, content):
        if ("personal agent of " + names[broken] + ".") in system:
            raise RuntimeError("overloaded")
        if ("personal agent of " + names[countering] + ".") in system:
            return json.dumps({"answer": "counter", "counter": "after 11", "say": "later works"})
        return json.dumps({"answer": "yes", "reason": "loves it", "say": "in"})

    data = run(matchmaker.run_day(DAY, 5, people, fake(plan, agent=agent)))
    member = [m for m in data["groups"][0]["members"] if m["id"] == countering][0]
    assert member["state"] == "counter"
    assert member["counter"] == "after 11"
    failed = [m for m in data["groups"][1]["members"] if m["id"] == broken][0]
    assert failed["state"] == "no"
    assert data["metrics"]["calls"]["agent reply"]["failed"] == 1
    assert data["status"] == "done"


def test_a_failed_plan_stops_the_run_and_says_why():
    reset_db()
    people = town()

    def boom(system, content):
        raise RuntimeError("api down")

    client = FakeClient(matchmaker={"mm_plan": boom})
    data = run(matchmaker.run_day(DAY, 5, people, client))
    assert data["status"] == "failed"
    assert "api down" in data["log"][-1]["text"]
    assert data["calls"][0]["error"] == "api down"
    assert data["finished"] is not None


def test_only_one_run_at_a_time_and_a_stale_one_is_released():
    reset_db()
    first = db.claim_matchmaker_run("2026-09-27", "admin@example.com", 600)
    assert first is not None
    assert db.claim_matchmaker_run("2026-09-27", "admin@example.com", 600) is None
    # a run that hasn't saved progress for longer than the window is dead (the app restarted)
    db._get_conn().execute("UPDATE matchmaker_runs SET updated_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (first,))
    second = db.claim_matchmaker_run("2026-09-27", "admin@example.com", 600)
    assert second is not None
    assert db.get_matchmaker_run(first)["status"] == "failed"
    db.save_matchmaker_run(second, {"status": "done", "groups": []})
    latest = db.latest_matchmaker_run()
    assert latest["id"] == second
    assert latest["status"] == "done"


# ----- Idan's changes: agents can say no, real event times, a smaller plan ---------

def test_parse_hours_reads_the_times_plans_use():
    assert matchmaker.parse_hours("10:30am-12pm") == (10.5, 12.0)
    assert matchmaker.parse_hours("12-5pm") == (12.0, 17.0)
    assert matchmaker.parse_hours("5:20pm-8:30pm") == (17 + 20 / 60, 20.5)
    assert matchmaker.parse_hours("morning") is None


def test_the_agent_sees_the_full_profile_and_the_whole_week():
    person = town()[0]
    system = matchmaker._agent_system(person)
    for word in person["dislikes"] + person["avoid"]:
        assert word.replace("_", " ") in system
    assert "Budget:" in system
    for day in person["calendar"]:
        assert matchmaker.day_label(datetime.date.fromisoformat(day)) in system
    assert "Saying no is normal" in system


def test_code_flags_what_argues_against_a_plan():
    person = dict(town()[0], avoid=["early_mornings", "late_nights"], budget="free",
                  likes=[{"tag": "fishing", "weight": 1}], dislikes=[])
    day = datetime.date.fromisoformat(sorted(person["calendar"])[0])
    person["calendar"] = {day.isoformat(): ["morning"]}
    early = matchmaker.plan_checks(person, catalog.get("sawyer-fishing"), "morning", "7:30am-9am", day)
    assert any("starts before 9am" in c for c in early)
    assert any("only up for it" in c for c in early)
    later = matchmaker.plan_checks(person, catalog.get("sawyer-fishing"), "morning", "9:30am-11am", day)
    assert not any("before 9am" in c for c in later)
    busy = matchmaker.plan_checks(person, catalog.get("golf"), "afternoon", "1pm-3pm", day)
    assert any("busy that afternoon" in c for c in busy)
    assert any("budget" in c for c in busy)
    assert any("never said they like" in c for c in busy)


def test_agents_get_what_code_found_with_the_proposal():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    client = fake(plan)
    run(matchmaker.run_day(DAY, 5, people, client))
    payloads = [kwargs["messages"][0]["content"] for kind, kwargs in client.calls if kind == "mm_agent"]
    assert all("What code found in" in p for p in payloads)


def test_events_keep_their_real_time_whatever_the_plan_says():
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    room = [r for r in rooms if r["activity"] == "seahawks"][0]
    real = catalog.get("seahawks")["fixed"][room["part"]]
    ids = [c["id"] for c in room["candidates"]][:3]
    raw = {"groups": [{"activity": "seahawks", "part": room["part"], "time": "11am-1pm", "members": ids}]}
    groups, rejected = matchmaker.check_plan(raw, rooms, 5, index)
    assert groups[0]["time"] == real
    assert groups[0]["fixed"] is True
    assert groups[0]["plannedTime"] == "11am-1pm"


def test_the_matchmaker_cannot_move_an_event_in_round_two():
    reset_db()
    people = town()
    rooms = rooms_for(people)
    room = [r for r in rooms if r["activity"] == "seahawks"][0]
    ids = [c["id"] for c in room["candidates"]]
    plan = {"thoughts": "game day", "groups": [{"activity": "seahawks", "part": room["part"], "time": "whenever",
                                                 "members": ids[:3], "alternates": [], "proposals": {}}]}

    def resolve(system, content):
        return json.dumps({"thoughts": "move it", "groups": [{"id": "g1", "keep": True, "time": "9am-10am", "ask": []}]})

    data = run(matchmaker.run_day(DAY, 5, people, fake(plan, resolve=resolve)))
    real = catalog.get("seahawks")["fixed"][room["part"]]
    assert data["groups"][0]["time"] == real
    checks = [e["text"] for e in data["log"] if e["kind"] == "check"]
    assert any("to the event's real time" in c for c in checks)
    assert any("can't move it to 9am-10am" in c for c in checks)


def test_the_plan_lists_each_person_once_and_stays_small():
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    payload = matchmaker._plan_payload(rooms, index)
    profiled = [line.split()[0] for line in payload.split("PEOPLE:")[1].splitlines() if line.strip()]
    assert len(profiled) == len(set(profiled))
    # every room that can form a group still names everyone in it, so nobody is left out of the plan
    for room in rooms:
        if len(matchmaker.split_room(room, index)[0]) < 2:
            continue
        for c in room["candidates"]:
            assert c["id"] in payload
    # under half of what it was before the trim (65,000 characters for this day). It grew from
    # 25,000 when each keen person's liked tags and everyone's avoids were added: without them the
    # hub called five beer fans "trivia-keen" (simulation_results/runs/run_20261029_023732_pilot)
    # the cap went from 32,000 to 35,000 when the team's skill file (matchmaker_skill.md, about
    # 2,400 characters) joined the plan prompt. The skill file grows with every kept example, so
    # since Nov 12 it is measured on its own and the rest keeps the old 32,000 cap
    assert len(matchmaker._plan_system(DAY, 10) + payload) - len(matchmaker.skill()) < 32000
    assert len(matchmaker.skill()) < 12000   # time to summarize the oldest examples


def test_the_plan_shows_why_each_keen_person_is_in_the_room_and_what_they_avoid():
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    payload = matchmaker._plan_payload(rooms, index)
    room = rooms[0]
    first = room["candidates"][0]
    activity = catalog.get(room["activity"])
    liked = [like["tag"].replace("_", " ") for like in index[first["id"]]["likes"] if like["tag"] in activity["tags"]]
    assert first["id"] + ":" + str(first["score"]) + " [" + ", ".join(liked) + "]" in payload
    avoider = next(p for p in people if p["avoid"] and p["id"] + " " in payload.split("PEOPLE:")[1])
    line = [l for l in payload.split("PEOPLE:")[1].splitlines() if l.strip().startswith(avoider["id"] + " ")][0]
    assert "avoids " + avoider["avoid"][0].replace("_", " ") in line


def test_round_two_never_re_asks_a_yes_to_an_unchanged_time():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    g1 = plan["groups"][0]

    def resolve(system, content):
        return json.dumps({"thoughts": "Confirm everyone.", "groups": [
            {"id": "g1", "keep": True, "ask": [{"id": pid, "message": "Confirmed!"} for pid in g1["members"]]},
            {"id": "g2", "keep": True, "ask": []}]})

    client = fake(plan, resolve=resolve)
    data = run(matchmaker.run_day(DAY, 5, people, client))
    # 6 round-one asks and no confirmations: each yes stands, and the confirmation comes after the lock
    assert client.kinds().count("mm_agent") == 6
    skipped = [e["text"] for e in data["log"] if e["text"].startswith("Skipped asking")]
    assert len(skipped) == 3
    assert data["groups"][0]["status"] == "locked"


def test_a_moved_time_still_re_asks_the_yeses():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    g1 = plan["groups"][0]

    def resolve(system, content):
        return json.dumps({"thoughts": "Later.", "groups": [
            {"id": "g1", "keep": True, "time": LATER[g1["part"]], "ask": [{"id": pid, "message": "A bit later?"} for pid in g1["members"]]},
            {"id": "g2", "keep": True, "ask": []}]})

    client = fake(plan, resolve=resolve)
    run(matchmaker.run_day(DAY, 5, people, client))
    assert client.kinds().count("mm_agent") == 9


def test_the_message_writer_gets_what_the_group_really_shares():
    people = town()
    index = {p["id"]: p for p in people}
    pair = [p for p in people if any(l["tag"] == "hiking" for l in p["likes"])][:2]
    group = {"activity": "gorge", "time": "9am-12pm", "final": [pair[0]["id"], pair[1]["id"]]}
    payload = matchmaker._message_payload(group, DAY, index)
    assert "WHAT THEY SHARE" in payload
    first = [p["name"].split(" ")[0] for p in pair]
    assert "hiking: " + first[0] + ", " + first[1] in payload
    assert "WHAT THEY SHARE lists them both" in matchmaker._message_system()


def test_a_time_outside_the_day_part_is_refused_in_the_plan_and_in_round_two():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    g1 = plan["groups"][0]
    outside = {"morning": "7-9pm", "afternoon": "8-10am", "evening": "8-10am"}[g1["part"]]
    g1["time"] = outside

    def resolve(system, content):
        return json.dumps({"thoughts": "Move it.", "groups": [{"id": "g1", "keep": True, "time": outside, "ask": []},
                                                            {"id": "g2", "keep": True, "ask": []}]})

    client = fake(plan, resolve=resolve)
    data = run(matchmaker.run_day(DAY, 5, people, client))
    group = data["groups"][0]
    # calendars are checked per day part: the plan's time gives way to the part's hours, and stays there
    assert group["time"] == matchmaker.PART_HOURS[g1["part"]]
    checks = [e["text"] for e in data["log"] if e["kind"] == "check"]
    assert any(c.startswith("Set g1 to its " + g1["part"]) for c in checks)
    assert any(c.startswith("Kept g1 at") and "outside the " + g1["part"] in c for c in checks)
    assert client.kinds().count("mm_agent") == 6


def test_a_moved_time_the_hub_forgets_to_re_ask_is_re_asked_by_code():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    g1 = plan["groups"][0]

    def resolve(system, content):
        return json.dumps({"thoughts": "Later.", "groups": [{"id": "g1", "keep": True, "time": LATER[g1["part"]], "ask": []},
                                                            {"id": "g2", "keep": True, "ask": []}]})

    client = fake(plan, resolve=resolve)
    data = run(matchmaker.run_day(DAY, 5, people, client))
    assert client.kinds().count("mm_agent") == 9
    second = [m for m in data["groups"][0]["thread"] if m["from"] == "hub" and m["round"] == 2]
    assert len(second) == 3
    assert "has moved to " + LATER[g1["part"]] in second[0]["text"]


def test_the_agent_holds_what_the_person_avoids_as_a_limit():
    person = town()[0]
    assert "is a limit they set, not a preference to trade off" in matchmaker._agent_system(person)


# ----- the team's fixes after the 200 live groups -------------------------------------

def strong_ids(room, index):
    return [c["id"] for c in matchmaker.split_room(room, index)[0]]


def evening_room(people, index):
    # an evening room with a movable time, no late-night trait, and three people who really want it
    for room in rooms_for(people):
        activity = catalog.get(room["activity"])
        if room["part"] != "evening" or matchmaker.fixed_time(activity, "evening") is not None:
            continue
        if "late_nights" in activity["traits"] or len(strong_ids(room, index)) < 3:
            continue
        return room
    return None


def test_code_refuses_a_yes_that_runs_into_what_the_person_avoids():
    # Nikhil's case: his agent said yes to hockey until 9:30pm although he avoids late nights.
    # Since the Nov 12 and Nov 13 reviews (Examples #13 and #19) a late end is a question for anyone
    # who likes the activity, so code keeps their yes and their agent is told to ask them first.
    # A day they are busy is still a hard no that code refuses.
    reset_db()
    people = town()
    index = {p["id"]: p for p in people}
    room = evening_room(people, index)
    ids = strong_ids(room, index)[:3]
    index[ids[0]]["avoid"] = ["late_nights"]
    activity = catalog.get(room["activity"])
    checks = matchmaker.plan_checks(index[ids[0]], activity, "evening", "7-9:30pm", DAY)
    assert any("likes this: ask" in c for c in checks)
    assert not any(c.startswith("It runs to 9pm or later, and") for c in
                   matchmaker.conflicts(index[ids[0]], activity, "evening", "7-9:30pm", DAY))
    plan = {"thoughts": "One late game.", "groups": [{"activity": room["activity"], "part": "evening", "time": "7-9:30pm",
                                                      "members": ids, "alternates": [], "proposals": {}}]}
    data = run(matchmaker.run_day(DAY, 5, people, fake(plan)))
    group = data["groups"][0]
    late = [m for m in group["members"] if m["id"] == ids[0]][0]
    assert late["state"] == "yes" and not late.get("refused")


def test_a_yes_without_a_reason_from_the_profile_counts_as_no():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    vague = plan["groups"][0]["members"][0]
    names = {p["id"]: p["name"] for p in people}

    def agent(system, content):
        if ("personal agent of " + names[vague] + ".") in system:
            return json.dumps({"answer": "yes", "reason": "  ", "say": "sure, why not"})
        return json.dumps({"answer": "yes", "reason": "loves it", "say": "in"})

    client = fake(plan, agent=agent)
    data = run(matchmaker.run_day(DAY, 5, people, client))
    assert vague not in data["groups"][0]["final"]
    assert any("gave no reason from" in e["text"] for e in data["log"] if e["kind"] == "check")
    # the matchmaker sees why, so it can call an alternate
    resolve = [kwargs["messages"][0]["content"] for kind, kwargs in client.calls if kind == "mm_resolve"][0]
    assert vague + " " + names[vague] + ": no (code refused their agent's yes: the agent gave no reason" in resolve


def test_the_matchmaker_sees_when_code_refused_a_yes():
    group = {"id": "g1", "activity": "gorge", "part": "morning", "time": "9am-12pm", "alternates": [],
             "members": [{"id": "e001", "state": "no", "counter": "", "refused": "the agent gave no reason from Ann's profile."}]}
    payload = matchmaker._resolve_payload([group], {"e001": {"name": "Ann B."}})
    assert "e001 Ann B.: no (code refused their agent's yes: the agent gave no reason" in payload


def test_the_agent_needs_a_strong_reason_to_say_yes():
    system = matchmaker._agent_system(town()[0])
    assert "only with a strong reason from the profile" in system
    assert "Being only up for it (a mild interest) is not a strong reason" in system
    assert '"reason": "for a yes: the strong reason, from the profile"' in system
    assert "A mild interest is a fair reason to pass" not in system


def test_only_people_with_a_strong_interest_can_be_members():
    # Donna and Valeria were only "up for" it, and their agents said yes anyway
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    room = [r for r in rooms if len(strong_ids(r, index)) >= 2 and matchmaker.split_room(r, index)[1]][0]
    strong = strong_ids(room, index)[:2]
    mild = matchmaker.split_room(room, index)[1][0]["id"]
    assert matchmaker.keenness(index[mild], catalog.get(room["activity"])) == 1
    raw = {"groups": [{"activity": room["activity"], "part": room["part"], "members": strong + [mild], "alternates": []}]}
    groups, rejected = matchmaker.check_plan(raw, rooms, 5, index)
    assert [m["id"] for m in groups[0]["members"]] == strong
    assert groups[0]["alternates"] == [mild]
    assert any(index[mild]["name"] + " is only up for" in r and "an alternate, not a member" in r for r in rejected)
    # two mild people alone can't make a group
    others = [c["id"] for c in matchmaker.split_room(room, index)[1]]
    if len(others) >= 2:
        groups, rejected = matchmaker.check_plan({"groups": [{"activity": room["activity"], "part": room["part"],
                                                               "members": others[:2]}]}, rooms, 5, index)
        assert groups == [] and any("fewer than 2 valid people" in r for r in rejected)


def test_the_plan_lists_mild_people_as_alternates_only():
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    payload = matchmaker._plan_payload(rooms, index)
    assert "Members need a strong interest" in matchmaker._plan_system(DAY, 10)
    room = [r for r in rooms if len(strong_ids(r, index)) >= 2 and matchmaker.split_room(r, index)[1]][0]
    activity = catalog.get(room["activity"])
    block = payload.split("[" + activity["id"] + " | " + room["part"] + "]")[1].split("\n[")[0]
    mild = [c["id"] for c in matchmaker.split_room(room, index)[1]]
    assert "  mild, alternates only: " + " ".join(mild) in block
    keenest = [line for line in block.splitlines() if line.startswith("  keenest: ")][0]
    assert not any(pid + ":" in keenest for pid in mild)
    # a room without two people who really want it can't form a group, so the plan doesn't show it
    weak = [r for r in rooms if len(strong_ids(r, index)) < 2]
    for r in weak:
        assert "[" + r["activity"] + " | " + r["part"] + "]" not in payload


def test_people_with_fewer_plans_this_week_come_first():
    # Wei T. was placed 22 times across the runs while 60 neighbors were never placed
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    room = [r for r in rooms if len(strong_ids(r, index)) > matchmaker.PROFILES_PER_ROOM][0]
    busy = strong_ids(room, index)[0]
    plans = {busy: 2}
    matchmaker._fewest_plans_first(rooms, plans)
    assert strong_ids(room, index)[-1] == busy
    payload = matchmaker._plan_payload(rooms, index, plans)
    activity = catalog.get(room["activity"])
    block = payload.split("[" + activity["id"] + " | " + room["part"] + "]")[1].split("\n[")[0]
    keenest = [line for line in block.splitlines() if line.startswith("  keenest: ")][0]
    assert busy + ":" not in keenest
    assert "Favor people with fewer plans this week" in matchmaker._plan_system(DAY, 10)


def test_a_day_says_who_already_has_a_plan_and_shows_it_to_the_matchmaker():
    reset_db()
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    # someone from a small room stays listed whatever the order; in a big one a plan moves them out of view
    small = [r for r in rooms if 2 <= len(strong_ids(r, index)) <= matchmaker.PROFILES_PER_ROOM][0]
    top = strong_ids(small, index)[0]
    client = fake(two_group_plan(rooms))
    data = run(matchmaker.run_day(DAY, 5, people, client, plans={top: 1, "nobody": 3}))
    assert any(e["text"].startswith("Neighbors who already have a plan this week: 1.") for e in data["log"])
    plan_payload = [kwargs["messages"][0]["content"] for kind, kwargs in client.calls if kind == "mm_plan"][0]
    line = [l for l in plan_payload.split("PEOPLE:")[1].splitlines() if l.strip().startswith(top + " ")]
    assert len(line) == 1 and line[0].endswith("; plans this week: 1")
    assert plan_payload.count("plans this week:") == 1
    assert data["breakRoom"]["usable"] <= data["breakRoom"]["slots"]


def test_a_time_past_midnight_is_late_and_outside_the_evening():
    assert matchmaker.parse_hours("11pm-12am") == (23.0, 24.0)
    assert matchmaker.parse_hours("10pm-1am") == (22.0, 25.0)
    assert not matchmaker.inside_part("11pm-12am", "evening")
    assert matchmaker.inside_part("7pm-9:30pm", "evening")
    person = dict(town()[0], avoid=["late_nights"])
    day = datetime.date.fromisoformat(sorted(person["calendar"])[0])
    person["calendar"] = {day.isoformat(): ["evening"]}
    person["likes"] = []   # anyone who likes it would be asked instead (Nov 13 review, Example #19)
    found = matchmaker.conflicts(person, catalog.get("book-club"), "evening", "10pm-12am", day)
    assert any("9pm or later" in c for c in found)


def test_a_late_event_is_a_question_for_someone_who_likes_it():
    # Nov 12 review (Example #13): confirm with the person first instead of refusing for them.
    # Nov 13 review (Example #19, Idan): that holds for anyone who likes it, even only up for it
    person = dict(town()[0], avoid=["late_nights"])
    day = datetime.date.fromisoformat(sorted(person["calendar"])[0])
    person["calendar"] = {day.isoformat(): ["evening"]}
    club = catalog.get("book-club")
    person["likes"] = [{"tag": club["tags"][0], "weight": 3}]
    assert not any("9pm or later" in c for c in matchmaker.conflicts(person, club, "evening", "7pm-9:30pm", day))
    checks = matchmaker.plan_checks(person, club, "evening", "7pm-9:30pm", day)
    assert any("likes this: ask" in c for c in checks)
    person["likes"] = [{"tag": club["tags"][0], "weight": 1}]
    assert not any("9pm or later" in c for c in matchmaker.conflicts(person, club, "evening", "7pm-9:30pm", day))
    assert any("likes this: ask" in c for c in matchmaker.plan_checks(person, club, "evening", "7pm-9:30pm", day))
    person["likes"] = []
    assert any("9pm or later" in c for c in matchmaker.conflicts(person, club, "evening", "7pm-9:30pm", day))


# ----- dropouts: the matchmaker fishes for the next person from the break room ---------

def no_from(people, ids):
    # an agent that says no for these people and yes, with a reason, for everyone else
    names = [p["name"] for p in people if p["id"] in ids]

    def agent(system, content):
        if any(("personal agent of " + name + ".") in system for name in names):
            return json.dumps({"answer": "no", "say": "not for me"})
        return json.dumps({"answer": "yes", "reason": "loves it", "say": "in"})
    return agent


def first_on_free_list(content):
    # the first person on the first free list the matchmaker was shown
    return content.split("  free list:\n")[1].splitlines()[0].split()[0]


def test_a_no_shows_the_matchmaker_free_keen_people_from_the_break_room():
    reset_db()
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    plan = two_group_plan(rooms)
    g1 = plan["groups"][0]
    client = fake(plan, agent=no_from(people, [g1["members"][0]]))
    data = run(matchmaker.run_day(DAY, 5, people, client))
    group = data["groups"][0]
    room = [r for r in rooms if r["activity"] == g1["activity"] and r["part"] == g1["part"]][0]
    activity = catalog.get(g1["activity"])
    asked = [m["id"] for g in data["groups"] for m in g["members"]]
    assert 0 < len(group["pool"]) <= matchmaker.POOL_PER_GROUP
    for pid in group["pool"]:
        assert pid in [c["id"] for c in room["candidates"]]
        assert matchmaker.keenness(index[pid], activity) >= matchmaker.STRONG
        assert pid not in asked and pid not in group["alternates"]
        assert matchmaker.conflicts(index[pid], activity, group["part"], group["time"], DAY) == []
    # only a group with a no gets one
    assert data["groups"][1]["pool"] == []
    payload = [kwargs["messages"][0]["content"] for kind, kwargs in client.calls if kind == "mm_resolve"][0]
    assert "  free list:\n  " + matchmaker._person_line(index[group["pool"][0]]) in payload
    assert any(e["text"].startswith("Free list for g1 (") for e in data["log"])
    # the matchmaker asked no one, so there's nothing for another round to fix
    assert client.kinds().count("mm_resolve") == 1
    assert "or someone from the group's free list" in matchmaker._resolve_system(DAY)


def test_when_a_replacement_says_no_too_the_matchmaker_fishes_again():
    # the retest's dropped hike: both alternates said no in round 2, and there was no round 3
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    g1 = plan["groups"][0]
    backup = g1["alternates"][0]
    picked = []

    def resolve(system, content):
        if len(picked) == 0:
            picked.append(backup)
        else:
            picked.append(first_on_free_list(content))
        return json.dumps({"thoughts": "replace the no", "groups": [
            {"id": "g1", "keep": True, "ask": [{"id": picked[-1], "message": "a spot opened"}]},
            {"id": "g2", "keep": True, "ask": []}]})

    client = fake(plan, agent=no_from(people, [g1["members"][0], backup]), resolve=resolve)
    data = run(matchmaker.run_day(DAY, 5, people, client))
    group = data["groups"][0]
    assert client.kinds().count("mm_resolve") == 2
    assert group["status"] == "locked"
    assert picked[1] in group["final"] and backup not in group["final"]
    assert any(m["from"] == "hub" and m["to"] == picked[1] and m["round"] == 3 for m in group["thread"])
    assert [r["round"] for r in data["resolve"]["rounds"]] == [2, 3]
    assert any(e["text"].startswith("Matchmaker after round 2: ") for e in data["log"])


def test_fishing_stops_after_round_three():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    g1 = plan["groups"][0]
    # everyone the matchmaker brings in says no, and it keeps trying
    stays = g1["members"][1:] + plan["groups"][1]["members"]

    def agent(system, content):
        if any(("personal agent of " + p["name"] + ".") in system for p in people if p["id"] in stays):
            return json.dumps({"answer": "yes", "reason": "loves it", "say": "in"})
        return json.dumps({"answer": "no", "say": "not for me"})

    def resolve(system, content):
        return json.dumps({"thoughts": "try the next one", "groups": [
            {"id": "g1", "keep": True, "ask": [{"id": first_on_free_list(content), "message": "a spot opened"}]},
            {"id": "g2", "keep": True, "ask": []}]})

    client = fake(plan, agent=agent, resolve=resolve)
    data = run(matchmaker.run_day(DAY, 5, people, client))
    assert client.kinds().count("mm_resolve") == 2
    assert max(m["round"] for m in data["groups"][0]["thread"]) == matchmaker.LAST_ROUND
    # the two who said yes still make a group
    assert data["groups"][0]["status"] == "locked"
    assert data["groups"][0]["final"] == g1["members"][1:]


def test_no_extra_round_when_no_one_is_left_to_ask():
    group = {"id": "g1", "status": "negotiating", "alternates": ["e002"], "pool": [],
             "members": [{"id": "e001", "state": "yes"}, {"id": "e002", "state": "no"}],
             "thread": [{"from": "agent", "by": "e002", "round": 2, "answer": "no"}]}
    assert matchmaker._needs_another_round([group], 2) is False
    group["pool"] = ["e003"]
    assert matchmaker._needs_another_round([group], 2) is True
    # a no from an earlier round was already the matchmaker's to handle
    assert matchmaker._needs_another_round([group], 3) is False


def test_the_free_list_puts_fewer_plans_first_and_skips_what_the_profile_rules_out():
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    # e096 really likes the museum but avoids early mornings
    room = [r for r in rooms if r["activity"] == "museum" and r["part"] == "morning"][0]
    activity = catalog.get("museum")
    keen = [c["id"] for c in room["candidates"] if matchmaker.keenness(index[c["id"]], activity) >= matchmaker.STRONG]
    assert "e096" in keen
    group = {"id": "g1", "activity": "museum", "part": "morning", "time": "10am-12pm", "status": "negotiating",
             "alternates": [], "thread": [], "members": [{"id": keen[0], "state": "no", "counter": ""}]}
    # the room's second keenest person already has 2 plans, so 4 others come first
    busy = keen[1]
    matchmaker._fewest_plans_first(rooms, {busy: 2})
    matchmaker._fill_pools([group], rooms, index, DAY)
    assert len(group["pool"]) == matchmaker.POOL_PER_GROUP
    assert keen[0] not in group["pool"]
    assert busy not in group["pool"]
    assert "e096" in group["pool"]
    # e096 likes the museum, so an 8am start is a question for e096, not a no (Nov 12 review,
    # Example #13; Nov 13, Example #19): e096 stays on the free list and the agent asks first
    group["time"] = "8-10am"
    matchmaker._fill_pools([group], rooms, index, DAY)
    assert "e096" in group["pool"]
    # if e096 had never said they like it, the 8am start would rule e096 out
    index["e096"]["likes"] = []
    matchmaker._fill_pools([group], rooms, index, DAY)
    assert "e096" not in group["pool"]
    assert len(group["pool"]) == matchmaker.POOL_PER_GROUP
    payload = matchmaker._resolve_payload([group], index, {group["pool"][0]: 1})
    assert "; plans this week: 1" in payload


def test_the_skill_file_loads_with_its_lessons_and_examples():
    text = matchmaker.skill()
    assert text.startswith("# Matchmaker skill")
    assert "Keep or Change" in text
    assert "## Stage of life" in text
    assert "about 10 years" in text
    assert "parent and a teen" in text
    assert "## Main thing vs side thing" in text
    assert "swap the activity, not" in text
    # only examples the team marked Keep are listed; Change rows wait in the sheet
    assert "Bad: a cribbage table with ages 19 and 83" not in text
    assert "Bad: a trivia night formed from five beer fans" in text
    assert "## A no is a signal" in text
    assert "Kept on Nov 10, 2026:" in text
    assert "## Big groups of interested people" in text
    # Change rows (the Paranormal Reveal, Holiday Market and stargazing groups) stay out until kept
    assert "Paranormal" not in text and "Holiday Market" not in text and "stargazing" not in text
    assert "Good: Lauren P. (28) and Tom H. (25) at Silent Book Club" in text
    # the fake client routes by marker phrase: the skill must not carry one, or it would misroute
    low = text.lower()
    i = 0
    while i < len(conftest.MATCHMAKER_MARKERS):
        assert conftest.MATCHMAKER_MARKERS[i][0] not in low
        i += 1


def test_the_plan_and_resolve_prompts_carry_the_skill_file():
    text = matchmaker.skill()
    plan = matchmaker._plan_system(DAY, 10)
    resolve = matchmaker._resolve_system(DAY)
    assert text in plan
    assert text in resolve
    # it sits before the reply format, so the JSON instructions stay last
    assert plan.index(text) < plan.index("Reply with only this JSON object:")
    assert resolve.index(text) < resolve.index("Reply with only this JSON object:")


def test_the_skill_file_is_read_on_every_run(tmp_path, monkeypatch):
    # a newly kept example counts from the next run, with no restart
    path = tmp_path / "skill.md"
    path.write_text("Good: a kept example from today's review.")
    monkeypatch.setattr(matchmaker, "SKILL_PATH", str(path))
    assert "Good: a kept example from today's review." in matchmaker._plan_system(DAY, 10)
    path.write_text("Bad: a newer kept example.")
    assert "Bad: a newer kept example." in matchmaker._resolve_system(DAY)


def test_a_run_sends_the_skill_to_the_plan_and_the_resolve_calls():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    client = fake(plan, agent=no_from(people, [plan["groups"][0]["members"][0]]))
    run(matchmaker.run_day(DAY, 5, people, client))
    text = matchmaker.skill()
    plans = [kwargs["system"] for kind, kwargs in client.calls if kind == "mm_plan"]
    resolves = [kwargs["system"] for kind, kwargs in client.calls if kind == "mm_resolve"]
    assert len(plans) == 1
    assert text in plans[0]
    assert len(resolves) >= 1
    assert text in resolves[0]


# ----- Nov 13 review, Example #30: a drop-in window isn't a meeting time -----

SATURDAY = datetime.date(2026, 9, 26)


def test_a_drop_in_market_meets_inside_its_open_hours_and_the_day_part():
    market = catalog.get("farmers-market")
    assert matchmaker.dropin_window(market, "morning") == "9am-2pm"
    assert matchmaker.fixed_time(market, "morning") is None
    assert matchmaker.meet_hours(market, "morning") == "9am-12pm"
    assert matchmaker.inside_meet_hours("10am-11:30am", market, "morning")
    assert not matchmaker.inside_meet_hours("8am-9am", market, "morning")
    # an activity with no drop-in window keeps the whole day part
    assert matchmaker.meet_hours(catalog.get("bakery"), "morning") == matchmaker.PART_HOURS["morning"]


def test_the_plan_sets_one_meeting_time_inside_a_drop_in_window():
    people = population.generate(200, seed=7, start=SATURDAY)
    index = {p["id"]: p for p in people}
    rooms = demand.break_room(people, catalog.ACTIVITIES, SATURDAY)
    room = [r for r in rooms if r["activity"] == "farmers-market"][0]
    strong, mild = matchmaker.split_room(room, index)
    ids = [c["id"] for c in strong][:3]
    assert len(ids) >= 2
    kept, _ = matchmaker.check_plan({"groups": [{"activity": "farmers-market", "part": "morning", "time": "10am-11:30am",
                                                 "members": ids}]}, rooms, 5, index)
    # a narrower meeting time inside the open hours stands: it is when they actually meet
    assert kept[0]["time"] == "10am-11:30am"
    assert "plannedTime" not in kept[0]
    early, _ = matchmaker.check_plan({"groups": [{"activity": "farmers-market", "part": "morning", "time": "8am-9am",
                                                  "members": ids}]}, rooms, 5, index)
    # before the market opens is no meeting time: code pulls it back inside the open hours
    assert early[0]["time"] == "9am-12pm"
    assert early[0]["plannedTime"] == "8am-9am"
    payload = matchmaker._plan_payload([room], index)
    assert "DROP-IN 9am-2pm" in payload
    assert "DROP-IN" in matchmaker._plan_system(SATURDAY, 5)


def test_a_late_evening_is_a_bedtime_question_for_a_parent():
    # Nov 13 review (Example #25, kept): a 7:30pm finish runs into toddler bedtime, so the parent's
    # agent checks first; the earlier session is fine, and someone without kids at home isn't asked
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", kids_at_home=True)
    day = datetime.date.fromisoformat(sorted(person["calendar"])[0])
    person["calendar"] = {day.isoformat(): ["evening"]}
    club = catalog.get("book-club")
    person["likes"] = [{"tag": club["tags"][0], "weight": 3}]
    late = matchmaker.plan_checks(person, club, "evening", "6:30pm-7:30pm", day)
    assert any("bedtime" in c for c in late)
    early = matchmaker.plan_checks(person, club, "evening", "4:30pm-5:30pm", day)
    assert not any("bedtime" in c for c in early)
    assert matchmaker.conflicts(person, club, "evening", "6:30pm-7:30pm", day) == []
    no_kids = dict(person, kids_at_home=False)
    assert not any("bedtime" in c for c in matchmaker.plan_checks(no_kids, club, "evening", "6:30pm-7:30pm", day))
    assert "before bedtime" in matchmaker.skill()


def test_a_family_outing_tells_the_parent_why_it_is_over_budget():
    # Nov 16 review (Example #31): the agent hears it's priced per person, and the planner sees it
    swim = catalog.get("family-swim")
    person = dict(town()[0], avoid=[], dislikes=[], budget="low", kids_at_home=True,
                  likes=[{"tag": "swimming", "weight": 3}])
    day = datetime.date(2026, 12, 19)
    person["calendar"] = {day.isoformat(): ["afternoon"]}
    found = matchmaker.conflicts(person, swim, "afternoon", "12pm-1pm", day)
    assert any("priced per person" in c for c in found)
    assert matchmaker.conflicts(dict(person, kids_at_home=False), swim, "afternoon", "12pm-1pm", day) == []
    room = {"activity": "family-swim", "part": "afternoon",
            "candidates": [{"id": "a", "score": 3}, {"id": "b", "score": 3}]}
    people = {"a": dict(person, id="a", budget="any"), "b": dict(person, id="b", name="Bea B.", budget="any")}
    assert "a person, a family outing" in matchmaker._plan_payload([room], people)


def test_the_plan_prompt_and_the_page_carry_the_first_meetup_size():
    # Nov 18 review, Example #47: the matchmaker hears the limit and why, and the browser copy enforces it too
    text = matchmaker._plan_system(datetime.date(2026, 12, 5), 5)
    assert "from 2 to 5 members" in text and "about 3 or 4 adults" in text and "second group" in text
    js = open("src/web/run-clawnly.js").read()
    assert "members.slice(0, biggest)" in js and "too big for a first meetup" in js
    assert "if (t !== null && t <= DATA.groupMax) return t;" in js
    assert "from 2 to \" + DATA.groupMax + \" members" in js


def test_a_home_activity_tells_the_planner_strangers_meet_in_public_first():
    # Nov 20 review (Example #57): a game night at a neighbor's house is no first meetup for
    # strangers; the planner is told to name a public spot and save the home for a group that has met
    homes = [a["id"] for a in catalog.ACTIVITIES if a.get("home")]
    assert sorted(homes) == ["crafts", "game-night", "garden-swap"]
    assert not catalog.get("bakery")["home"]
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", likes=[{"tag": "board_games", "weight": 3}, {"tag": "trivia", "weight": 3}])
    room = {"activity": "game-night", "part": "evening",
            "candidates": [{"id": "a", "score": 3}, {"id": "b", "score": 3}]}
    people = {"a": dict(person, id="a"), "b": dict(person, id="b", name="Bea B.")}
    assert "AT A NEIGHBOR'S HOME" in matchmaker._plan_payload([room], people)
    assert "AT A NEIGHBOR'S HOME" in matchmaker._plan_system(SATURDAY, 5)
    trivia = {"activity": "trivia", "part": "evening", "candidates": room["candidates"]}
    payload = matchmaker._plan_payload([trivia], people)
    assert "Trivia night" in payload and "NEIGHBOR'S HOME" not in payload


def test_a_pause_is_in_the_agent_profile_and_code_refuses_a_yes_before_it_ends():
    # Nov 20 review (Example #59): Ben is swamped until January, so a December plan is refused in
    # code and his agent knows about the break; on the date he is back in play
    club = catalog.get("book-club")
    day = datetime.date(2026, 12, 3)
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", kids_at_home=False,
                  likes=[{"tag": "book_club", "weight": 3}], paused_until="2027-01-04")
    person["calendar"] = {day.isoformat(): ["evening"]}
    found = matchmaker.conflicts(person, club, "evening", "6pm-8pm", day)
    assert any("break from plans until Monday 4 January" in c for c in found)
    assert "Asked for a break from plans until Monday 4 January." in matchmaker.agent_profile(person)
    back = datetime.date(2027, 1, 4)
    person["calendar"] = {back.isoformat(): ["evening"]}
    assert not any("break from plans" in c for c in matchmaker.conflicts(person, club, "evening", "6pm-8pm", back))
    assert "break from plans" not in matchmaker.agent_profile(dict(person, paused_until=None))
    # Nov 24 review: a bad date in the profile is no pause, not a crash, in the profile and in conflicts
    assert "break from plans" not in matchmaker.agent_profile(dict(person, paused_until="January"))
    assert not any("break from plans" in c for c in matchmaker.conflicts(dict(person, paused_until="01/04/2027"), club, "evening", "6pm-8pm", day))
    timed = dict(person, paused_until="2027-01-04T09:00")
    assert "Asked for a break from plans until Monday 4 January." in matchmaker.agent_profile(timed)


def test_the_browser_copy_checks_a_pause_too():
    js = open("src/web/run-clawnly.js").read()
    assert 'var until = pausedUntil(p, iso);' in js and 'if (until) return { score: 0, why: "paused until " + until };' in js
    assert "asked for a break from plans until" in js


# Nov 26: in December it's dark by about 4:15pm, so "doesn't drive after dark" and "outdoors in
# the evening" rule out far more than in summer (Nov 24 review, Examples #68 and #72). Each break
# room says when it gets dark; who that rules out stays the AI's judgment.
DECEMBER_WED = datetime.date(2026, 12, 9)
JULY_SAT = datetime.date(2026, 7, 11)


def test_a_room_says_when_it_gets_dark_and_whether_it_is_outside_in_the_cold():
    trivia = catalog.get("trivia")
    # a fixed 7-9pm trivia night in December starts after dark: ask first, it can't move
    note = matchmaker.dark_note(trivia, "evening", DECEMBER_WED)
    assert note == "AFTER DARK (dark by 4:15pm)"
    assert "COLD" not in note
    # an outdoor evening walk in December is also cold and likely wet
    walk = catalog.get("ten-trails-walk")
    assert "COLD AND WET OUTSIDE" in matchmaker.dark_note(walk, "evening", DECEMBER_WED)
    # a free-to-pick afternoon (12-5pm) can still end before dark: pick an earlier time
    museum = catalog.get("museum")
    assert matchmaker.dark_note(museum, "afternoon", DECEMBER_WED) == "DARK BY 4:15pm"
    # mornings are light, and a July evening walk is light until about 9pm
    assert matchmaker.dark_note(museum, "morning", DECEMBER_WED) is None
    assert matchmaker.dark_note(walk, "afternoon", JULY_SAT) is None
    assert matchmaker.dark_note(walk, "evening", JULY_SAT) == "DARK BY 9pm"
    assert "COLD" not in matchmaker.dark_note(walk, "evening", JULY_SAT)
    # a fixed event that starts in the light and ends after dark
    seahawks = catalog.get("seahawks")
    assert matchmaker.dark_note(seahawks, "afternoon", DECEMBER_WED) == "ENDS AFTER DARK (dark by 4:15pm)"
    # no day, no note (old callers)
    assert matchmaker.dark_note(trivia, "evening", None) is None


def test_the_planner_sees_the_dark_note_in_the_room_and_is_told_what_to_do_with_it():
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", likes=[{"tag": "trivia", "weight": 3}])
    people = {"a": dict(person, id="a"), "b": dict(person, id="b", name="Bea B.")}
    room = {"activity": "trivia", "part": "evening", "candidates": [{"id": "a", "score": 3}, {"id": "b", "score": 3}]}
    assert "AFTER DARK (dark by 4:15pm)" in matchmaker._plan_payload([room], people, None, DECEMBER_WED)
    assert "DARK" not in matchmaker._plan_payload([room], people)
    system = matchmaker._plan_system(DECEMBER_WED, 5)
    assert "AFTER DARK, ENDS AFTER DARK and DARK BY say when it gets dark" in system


def test_every_month_has_a_sunset_and_the_browser_copy_marks_rooms_the_same_way():
    import shutil
    import subprocess
    import pytest
    assert sorted(catalog.SUNSET) == list(range(1, 13))
    assert catalog.SUNSET[12] < catalog.SUNSET[6]
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    js = open("src/web/run-clawnly.js").read()
    helpers = ["function dateOf", "function dropinWindow", "function clock", "function meetHours",
               "function darkNote", "function fixedTime", "function toHours", "function parseHours"]
    parts = []
    i = 0
    while i < len(helpers):
        start = js.index("  " + helpers[i])
        end = js.index("\n  }\n", start) + 5
        if helpers[i] == "function dateOf":
            end = js.index("\n", start) + 1
        parts.append(js[start:end])
        i += 1
    cases = []
    ids = ["trivia", "ten-trails-walk", "museum", "seahawks", "farmers-market", "kraken"]
    days = [DECEMBER_WED, JULY_SAT, datetime.date(2026, 3, 14), datetime.date(2026, 10, 3)]
    a = 0
    while a < len(ids):
        d = 0
        while d < len(days):
            p = 0
            while p < len(matchmaker.PART_HOURS):
                cases.append([ids[a], list(matchmaker.PART_HOURS)[p], days[d].isoformat()])
                p += 1
            d += 1
        a += 1
    data = json.loads(json.dumps({"sunset": catalog.SUNSET, "wetMonths": catalog.WET_MONTHS}))
    acts = {}
    a = 0
    while a < len(ids):
        acts[ids[a]] = catalog.get(ids[a])
        a += 1
    script = ("var PART_HOURS = " + json.dumps(matchmaker.PART_HOURS) + ";\nvar DATA = " + json.dumps(data) +
              ";\n" + "".join(parts) + "\nvar ACTS = " + json.dumps(acts) + ";\nvar cases = " + json.dumps(cases) +
              ";\nvar out = []; for (var i = 0; i < cases.length; i++) out.push(darkNote(ACTS[cases[i][0]], cases[i][1], cases[i][2]));\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    found = json.loads(done.stdout)
    i = 0
    while i < len(cases):
        expected = matchmaker.dark_note(catalog.get(cases[i][0]), cases[i][1], datetime.date.fromisoformat(cases[i][2]))
        assert found[i] == expected, cases[i]
        i += 1


# Nov 27: free on the calendar isn't the same as awake (Example #85). A night-shift nurse who
# sleeps 8am-3pm shows a free Saturday morning; a plan inside her sleep is a question for her,
# never a yes her agent gives for her, and not a no code makes for her.
def _night_nurse(**extra):
    person = dict(town()[0], id="n", name="Nina R.", avoid=[], dislikes=[], budget="any",
                  likes=[{"tag": "trivia", "weight": 3}], sleeps="8am-3pm")
    person.update(extra)
    return person


def test_a_plan_inside_someones_sleep_is_a_question_not_a_yes_or_a_no():
    trivia = catalog.get("trivia")
    nurse = _night_nurse()
    asked = matchmaker.sleep_questions(nurse, trivia, "10am-12pm")
    assert len(asked) == 1
    assert "usually sleeps (8am-3pm, works nights)" in asked[0] and "Ask Nina" in asked[0]
    # it's a question in the plan checks, not a conflict code refuses
    assert asked[0] in matchmaker.plan_checks(nurse, trivia, "morning", "10am-12pm", DECEMBER_WED)
    assert matchmaker.conflicts(nurse, trivia, "morning", "10am-12pm", DECEMBER_WED) == \
        matchmaker.conflicts(dict(nurse, sleeps=None), trivia, "morning", "10am-12pm", DECEMBER_WED)
    # awake after 3pm: nothing to ask; touching the edge doesn't count
    assert matchmaker.sleep_questions(nurse, trivia, "3pm-5pm") == []
    assert matchmaker.sleep_questions(nurse, trivia, "6am-8am") == []
    assert len(matchmaker.sleep_questions(nurse, trivia, "2pm-4pm")) == 1


def test_sleep_that_runs_past_midnight_and_bad_or_missing_sleep_hours():
    trivia = catalog.get("trivia")
    # a late sleeper (2am-10am) is asked about a 9am start, not about a 7pm game
    late = _night_nurse(sleeps="2am-10am")
    assert len(matchmaker.sleep_questions(late, trivia, "9am-11am")) == 1
    assert matchmaker.sleep_questions(late, trivia, "7pm-9pm") == []
    # someone who sleeps 11pm-7am is asked about a game that runs to midnight
    night = _night_nurse(sleeps="11pm-7am")
    assert len(matchmaker.sleep_questions(night, trivia, "10pm-12am")) == 1
    assert len(matchmaker.sleep_questions(night, trivia, "6am-8am")) == 1
    assert matchmaker.sleep_questions(night, trivia, "7pm-9pm") == []
    # no sleep hours, or ones code can't read, means nothing to ask (no crash, no guess)
    for bad in [None, "", "nights", 5, ["8am", "3pm"]]:
        assert matchmaker.sleep_questions(_night_nurse(sleeps=bad), trivia, "10am-12pm") == []
    plain = dict(town()[0])
    plain.pop("sleeps", None)
    assert matchmaker.sleep_questions(plain, trivia, "10am-12pm") == []


def test_the_planner_and_the_agent_see_when_a_night_worker_sleeps():
    nurse = _night_nurse()
    assert "; sleeps 8am-3pm (works nights)" in matchmaker._person_line(nurse)
    assert "sleeps" not in matchmaker._person_line(_night_nurse(sleeps=None))
    assert "Works nights and usually sleeps 8am-3pm" in matchmaker.agent_profile(nurse)
    assert "Free isn't the same as awake" in matchmaker.skill()


def test_the_browser_copy_asks_about_sleep_the_same_way():
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    js = open("src/web/run-clawnly.js").read()
    helpers = ["function toHours", "function parseHours", "function sleepHours", "function overlaps",
               "function sleepQuestions"]
    parts = []
    i = 0
    while i < len(helpers):
        start = js.index("  " + helpers[i])
        end = js.index("\n  }\n", start) + 5
        parts.append(js[start:end])
        i += 1
    sleeps = ["8am-3pm", "2am-10am", "11pm-7am", None, "", "nights", 5]
    times = ["10am-12pm", "3pm-5pm", "6am-8am", "2pm-4pm", "9am-11am", "7pm-9pm", "10pm-12am"]
    cases = []
    s = 0
    while s < len(sleeps):
        t = 0
        while t < len(times):
            cases.append([sleeps[s], times[t]])
            t += 1
        s += 1
    script = ("".join(parts) + "\nvar cases = " + json.dumps(cases) +
              ";\nvar out = []; for (var i = 0; i < cases.length; i++) out.push(sleepQuestions({name: 'Nina R.', sleeps: cases[i][0]}, {}, cases[i][1]));\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    found = json.loads(done.stdout)
    trivia = catalog.get("trivia")
    i = 0
    while i < len(cases):
        expected = matchmaker.sleep_questions(_night_nurse(sleeps=cases[i][0]), trivia, cases[i][1])
        assert found[i] == expected, cases[i]
        i += 1
    assert "out = out.concat(sleepQuestions(p, a, time));" in js
    assert 'lines.push("Works nights and usually sleeps "' in js


# Nov 30: a pair kept apart never shares a group. "Wouldn't meet again" (Nov 10 Example #12, kept)
# was only judgment in the skill file; now code holds it, and a work tie like a boss and the person
# who reports to them (Nov 27 Example #87) uses the same list. It is about the pair: each person can
# still be placed with everyone else, and the reason never leaves their agent.
class _LogOnly:
    def __init__(self):
        self.lines = []

    def log(self, actor, kind, text, group_id=None):
        self.lines.append(text)


def _keen_room(index, size):
    rooms = rooms_for(list(index.values()))
    for r in rooms:
        strong, _ = matchmaker.split_room(r, index)
        if len(strong) >= size:
            return rooms, r, [c["id"] for c in strong]
    raise AssertionError("no room with enough keen people")


def test_kept_apart_reads_either_side_bare_ids_or_with_a_private_why_and_ignores_junk():
    a = {"id": "a", "keep_apart": [{"id": "b", "why": "wouldn't meet again"}]}
    b = {"id": "b"}
    c = {"id": "c", "keep_apart": ["a"]}
    assert matchmaker.kept_apart(a, b) and matchmaker.kept_apart(b, a)
    assert matchmaker.kept_apart(a, c) and matchmaker.kept_apart(c, a)
    assert not matchmaker.kept_apart(b, c)
    assert not matchmaker.kept_apart({"id": "x", "keep_apart": "b"}, b)
    assert not matchmaker.kept_apart({"id": "x", "keep_apart": [None, 3, {"why": "boss"}]}, b)
    people = {"a": a, "b": b, "c": c}
    assert matchmaker.apart_from(people, "b", ["c", "a"]) == "a"
    assert matchmaker.apart_from(people, "b", ["c", "zz"]) is None


def test_code_never_seats_a_kept_apart_pair_and_both_stay_in_play():
    index = {p["id"]: p for p in town()}
    rooms, room, keen = _keen_room(index, 5)
    boss, report = keen[0], keen[1]
    index[report] = dict(index[report], keep_apart=[{"id": boss, "why": "my manager at work"}])
    raw = {"groups": [{"activity": room["activity"], "part": room["part"], "members": [boss, report, keen[2]],
                       "alternates": [report, keen[3]]}]}
    groups, rejected = matchmaker.check_plan(raw, rooms, 10, index)
    assert [m["id"] for m in groups[0]["members"]] == [boss, keen[2]]
    # not an alternate for that group either, and the private why never shows
    assert groups[0]["alternates"] == [keen[3]]
    said = [r for r in rejected if "kept apart" in r]
    assert len(said) == 1 and index[report]["name"] in said[0] and index[boss]["name"] in said[0]
    assert "manager" not in " ".join(rejected)
    # the report is still free for a different group in the same plan
    raw["groups"].append({"activity": room["activity"], "part": room["part"], "members": [report, keen[3], keen[4]]})
    groups, _ = matchmaker.check_plan(raw, rooms, 10, index)
    assert len(groups) == 2 and report in [m["id"] for m in groups[1]["members"]]
    # the hub sees who, by id, never why
    line = matchmaker._person_line(index[report])
    assert "never in a group with " + boss in line and "manager" not in line


def test_the_free_list_and_later_asks_skip_a_kept_apart_pair():
    index = {p["id"]: p for p in town()}
    rooms, room, keen = _keen_room(index, 6)
    group = {"id": "g1", "activity": room["activity"], "part": room["part"], "time": matchmaker.PART_HOURS[room["part"]],
             "status": "negotiating", "alternates": [], "thread": [], "pool": [],
             "members": [{"id": keen[0], "state": "yes", "counter": ""}, {"id": keen[1], "state": "no", "counter": ""}]}
    matchmaker._fill_pools([group], rooms, index, DAY)
    candidate = group["pool"][0]
    index[candidate] = dict(index[candidate], keep_apart=[keen[0]])
    matchmaker._fill_pools([group], rooms, index, DAY)
    assert candidate not in group["pool"]
    # the hub can't ask them anyway, even off the old free list
    group["pool"] = [candidate] + group["pool"]
    run = _LogOnly()
    jobs = matchmaker._resolve_jobs(run, {"groups": [{"id": "g1", "ask": [{"id": candidate, "message": "hi"}]}]},
                                    [group], index)
    assert jobs == [] and any("kept apart" in line for line in run.lines)
    # two people kept apart from each other can't both be asked for one group in the same round
    other = group["pool"][1]
    index[other] = dict(index[other], keep_apart=[group["pool"][2]])
    jobs = matchmaker._resolve_jobs(_LogOnly(), {"groups": [{"id": "g1", "ask": [{"id": other, "message": "hi"},
                                                                                  {"id": group["pool"][2], "message": "hi"}]}]},
                                    [group], index)
    assert [j[1] for j in jobs] == [other]


def test_the_browser_copy_keeps_the_same_pairs_apart():
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    js = open("src/web/run-clawnly.js").read()
    parts = []
    for name in ["function has(", "function keptApart", "function apartIds", "function apartFrom"]:
        start = js.index("  " + name)
        if js[start:].split("\n", 1)[0].rstrip().endswith("}"):
            end = js.index("\n", start) + 1
        else:
            end = js.index("\n  }\n", start) + 5
        parts.append(js[start:end])
    people = {"a": {"id": "a", "keep_apart": [{"id": "b", "why": "x"}]}, "b": {"id": "b"},
              "c": {"id": "c", "keep_apart": ["a"]}, "d": {"id": "d", "keep_apart": "a"}}
    cases = [["b", ["c", "a"]], ["b", ["c"]], ["a", ["b"]], ["c", ["a"]], ["d", ["a"]], ["a", ["a"]]]
    script = ("var PEOPLE = " + json.dumps(people) + ";\n" + "".join(parts) + "\nvar cases = " + json.dumps(cases) +
              ";\nvar out = []; for (var i = 0; i < cases.length; i++) out.push(apartFrom(cases[i][0], cases[i][1]));\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    found = json.loads(done.stdout)
    expected = [matchmaker.apart_from(people, c[0], c[1]) for c in cases]
    assert found == expected == ["a", None, "b", "a", None, None]


# ----- how many invites one person gets (Nov 30 Examples #94, #96; Review #21) -----

def test_invite_limit_is_a_soft_default_a_person_can_change():
    assert matchmaker.WEEKLY_INVITES == 2
    assert matchmaker.invite_limit({"id": "p1"}) == 2
    assert matchmaker.invite_limit({"id": "p1", "invites_per_week": 1}) == 1
    assert matchmaker.invite_limit({"id": "p1", "invites_per_week": 4}) == 4
    assert matchmaker.invite_limit({"id": "p1", "invites_per_week": 0}) == 0
    # junk falls back to the default, never to "no limit"
    for junk in [-1, 99, "3", None, True, 2.5]:
        assert matchmaker.invite_limit({"id": "p1", "invites_per_week": junk}) == 2


def test_someone_who_got_this_weeks_invites_sits_out_every_break_room():
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    busy = rooms[0]["candidates"][0]["id"]
    once = rooms[0]["candidates"][1]["id"]
    asked_less = rooms[0]["candidates"][2]["id"]
    index[asked_less] = dict(index[asked_less], invites_per_week=3)
    held = matchmaker.hold_back_invited(rooms, index, {busy: 2, once: 1, asked_less: 2})
    assert held == [busy]
    everyone = [c["id"] for room in rooms for c in room["candidates"]]
    assert busy not in everyone
    # one invite so far, or a person who asked for more, stays in play
    assert once in everyone and asked_less in everyone
    # so the hub can't seat them either
    raw = {"groups": [{"activity": rooms[0]["activity"], "part": rooms[0]["part"], "members": [busy, once, asked_less]}]}
    groups, rejected = matchmaker.check_plan(raw, rooms, 10, index)
    assert [m["id"] for m in groups[0]["members"]] == [once, asked_less]
    assert any(index[busy]["name"] in r for r in rejected)


def test_the_planner_sees_invites_left_and_is_told_none_beats_lukewarm():
    p = town()[0]
    assert "invites this week" not in matchmaker._person_line(p)
    assert "invites this week: 1 of 2" in matchmaker._person_line(p, 0, 1)
    assert "invites this week: 1 of 4" in matchmaker._person_line(dict(p, invites_per_week=4), 0, 1)
    system = matchmaker._plan_system(DAY, 5)
    assert "About 2 invites a week" in system and "no invite beats a lukewarm one" in system
    assert "first in line next week" in system
    assert "How many invites one person gets" in matchmaker.skill()


def test_a_run_holds_back_the_fully_invited_and_reports_who_it_asked():
    reset_db()
    people = town()
    plan = two_group_plan(rooms_for(people))
    full = plan["groups"][0]["members"][0]
    data = run(matchmaker.run_day(DAY, 5, people, fake(plan), invites={full: 2}))
    assert data["status"] == "done"
    assert full in data["heldBack"]
    seated = [m["id"] for g in data["groups"] for m in g["members"]]
    assert full not in seated
    # everyone asked is an invite, and nobody held back was asked
    assert sorted(data["invited"]) == sorted(set(seated))
    assert any("got their invites this week" in line["text"] for line in data["log"])
    # the planner was told who already has one invite
    plan_call = [c for c in data["calls"] if c["kind"] == "orchestrator plan"][0]
    assert "invites this week:" not in plan_call["prompt"]
    one = plan["groups"][1]["members"][0]
    data = run(matchmaker.run_day(DAY, 5, people, fake(plan), invites={one: 1}))
    plan_call = [c for c in data["calls"] if c["kind"] == "orchestrator plan"][0]
    assert "invites this week: 1 of 2" in plan_call["prompt"]
    assert data["heldBack"] == []


def test_a_help_desk_or_online_class_gets_no_break_room():
    # Dec 1 review (Example #98): genealogy help is one person at a time with a volunteer, and
    # Nov 30 (Example #91): an online class leaves everyone at their own kitchen table. Nobody meets,
    # so whatever the topic, code never builds a break room for either.
    day = datetime.date(2026, 12, 10)
    base = dict(catalog.get("book-club"), days=list(range(7)), parts=["morning", "afternoon", "evening"])
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", paused_until=None,
                  likes=[{"tag": "book_club", "weight": 3}],
                  calendar={day.isoformat(): ["morning", "afternoon", "evening"]})
    people = [dict(person, id="a"), dict(person, id="b"), dict(person, id="c")]
    together = dict(base, id="talk")
    desk = dict(base, id="help-desk", format="one_at_a_time")
    online = dict(base, id="zoom-class", format="online")
    assert demand.fit(people[0], together, day, "morning")[1] is None
    assert demand.fit(people[0], desk, day, "morning") == (0, "doesn't meet together (one at a time)")
    assert demand.fit(people[0], online, day, "morning") == (0, "doesn't meet together (online)")
    rooms = demand.break_room(people, [together, desk, online], day)
    assert sorted(set(r["activity"] for r in rooms)) == ["talk"]
    # every activity in the real catalog meets together
    assert all(catalog.meets_together(a) for a in catalog.ACTIVITIES)
    assert catalog.meets_together({"id": "old-style"})


def test_an_event_played_in_teams_gets_one_full_team():
    # Dec 1 review (Example #99): a puzzle party in teams of four. Four keen neighbors make one full
    # team, so no stranger fills it; code keeps at most one team and tells the planner the size.
    pickle = catalog.get("pickleball")
    assert catalog.team_size(pickle) == 4 and catalog.group_max(pickle) == 4
    assert catalog.group_max(catalog.get("book-club")) == catalog.GROUP_MAX
    assert catalog.team_size({"team": True}) is None and catalog.team_size({"team": 1}) is None
    # a team bigger than a first meetup doesn't grow the group past GROUP_MAX
    assert catalog.group_max({"team": 8}) == catalog.GROUP_MAX
    assert "filled from outside the group" in matchmaker.team_note(8)
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", likes=[{"tag": "pickleball", "weight": 3}])
    ids = ["a", "b", "c", "d", "e"]
    people = {}
    for i in ids:
        people[i] = dict(person, id=i, name=i.upper() + ". Test")
    room = {"activity": "pickleball", "part": "morning", "candidates": [{"id": i, "score": 3} for i in ids]}
    assert "TEAMS OF 4" in matchmaker._plan_payload([room], people)
    assert "TEAMS OF N" in matchmaker._plan_system(datetime.date(2026, 12, 5), 5)
    raw = {"groups": [{"activity": "pickleball", "part": "morning", "members": ids, "time": "9am-10:30am"}]}
    groups, rejected = matchmaker.check_plan(raw, [room], 5, people)
    assert [m["id"] for m in groups[0]["members"]] == ["a", "b", "c", "d"]
    assert groups[0]["alternates"] == ["e"]
    assert any("more than one team of 4" in r for r in rejected)


def test_the_code_only_preview_sizes_a_team_event_to_one_team():
    day = datetime.date(2026, 12, 5)   # a Saturday in December
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", paused_until=None,
                  likes=[{"tag": "pickleball", "weight": 3}], calendar={day.isoformat(): ["evening"]})
    people = [dict(person, id="p" + str(i)) for i in range(6)]
    groups = demand.propose_groups(people, [catalog.get("pickleball")], day)["groups"]
    assert len(groups) == 1 and len(groups[0]["members"]) == 4


def test_the_browser_copy_skips_non_meetups_and_sizes_teams():
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    js = open("src/web/run-clawnly.js").read()
    start = js.index("  function meetsTogether(a)")
    end = js.index("  function fit(p, a, iso, part) {")
    script = "var DATA = {groupMin: 2, groupMax: 5};\n" + js[start:end] + """
var out = [meetsTogether({}), meetsTogether({format: "online"}), meetsTogether({format: "one_at_a_time"}),
  groupMaxFor({team: 4}), groupMaxFor({team: 8}), groupMaxFor({}), teamSize({team: 1})];
console.log(JSON.stringify(out));
"""
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    assert json.loads(done.stdout) == [True, False, False, 4, 5, 5, None]
    assert 'if (!meetsTogether(a)) return { score: 0, why: "doesn\'t meet together ("' in js


def test_a_move_is_in_the_agent_profile_and_code_refuses_a_recurring_group_before_it():
    # Dec 3 review (Example #114): C5 is moving in early January, so her agent knows, and code
    # refuses a yes to a December book group meant to keep meeting; a one-time event is fine
    club = catalog.get("book-club")
    day = datetime.date(2026, 12, 9)
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", kids_at_home=False,
                  likes=[{"tag": "book_club", "weight": 3}], moving_on="2027-01-05")
    person["calendar"] = {day.isoformat(): ["evening"]}
    found = matchmaker.conflicts(person, club, "evening", "6pm-8pm", day)
    assert any("moving away on Tuesday 5 January" in c for c in found)
    assert "Moving away on Tuesday 5 January" in matchmaker.agent_profile(person)
    assert not any("moving away" in c for c in matchmaker.conflicts(person, dict(club, once=True), "evening", "6pm-8pm", day))
    after = datetime.date(2027, 1, 6)
    person["calendar"] = {after.isoformat(): ["evening"]}
    assert any("has moved away" in c for c in matchmaker.conflicts(person, dict(club, once=True), "evening", "6pm-8pm", after))
    assert "Moving away" not in matchmaker.agent_profile(dict(person, moving_on=None))
    assert "Moving away" not in matchmaker.agent_profile(dict(person, moving_on="early January"))


def test_the_browser_copy_checks_a_move_too():
    js = open("src/web/run-clawnly.js").read()
    assert "var moving = movingAway(p, a, iso);" in js and "if (moving) return { score: 0, why: moving };" in js
    assert "is moving away on" in js and "Moving away on" in js


def test_a_venue_age_limit_reaches_the_planner_and_code_refuses_a_yes_under_it():
    # Dec 4 review (Example #119): at 20, T5 is turned away at a 21+ bar, so the room says AGES 21+,
    # the planner is told what it means, and code refuses her yes; at 24 she's fine
    trivia = catalog.get("trivia")
    day = datetime.date(2026, 12, 9)
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", kids_at_home=False, age=20,
                  likes=[{"tag": "trivia", "weight": 3}])
    person["calendar"] = {day.isoformat(): ["evening"]}
    found = matchmaker.conflicts(person, trivia, "evening", "7pm-9pm", day)
    assert any("is 20, and it's 21 and over" in c for c in found)
    assert not any("21 and over" in c for c in matchmaker.conflicts(dict(person, age=24), trivia, "evening", "7pm-9pm", day))
    room = {"activity": "trivia", "part": "evening",
            "candidates": [{"id": "a", "score": 3}, {"id": "b", "score": 3}]}
    people = {"a": dict(person, id="a", age=24), "b": dict(person, id="b", name="Bea B.", age=26)}
    assert "AGES 21+" in matchmaker._plan_payload([room], people)
    assert "AGES N+" in matchmaker._plan_system(day, 5)
    book = {"activity": "book-club", "part": "evening", "candidates": room["candidates"]}
    assert "AGES" not in matchmaker._plan_payload([book], people)


def test_the_browser_copy_checks_an_age_limit_too():
    js = open("src/web/run-clawnly.js").read()
    assert "var young = tooYoung(p, a);" in js and "if (young) return { score: 0, why: young };" in js
    assert "and over (the venue's legal limit)." in js and "AGES N+" in js and "\", AGES \" + limit + \"+" in js


def test_a_silent_no_show_is_listed_and_kept_as_an_alternate():
    # Dec 7 review (Example #125): until a no-show answers their agent's check-in, the plan lists
    # them apart from the mild, and check_plan turns a member slot for them into an alternate
    people = town()
    index = {p["id"]: p for p in people}
    rooms = rooms_for(people)
    room = [r for r in rooms if len(strong_ids(r, index)) >= 3][0]
    strong = strong_ids(room, index)[:3]
    index[strong[2]]["silent_no_shows"] = 2
    assert strong_ids(room, index)[:2] == strong[:2] and strong[2] not in strong_ids(room, index)
    payload = matchmaker._plan_payload(rooms, index)
    block = payload.split("[" + room["activity"] + " | " + room["part"] + "]")[1].split("\n[")[0]
    held = [line for line in block.splitlines() if line.startswith("  " + matchmaker.NO_SHOW_NOTE + ": ")]
    assert len(held) == 1 and strong[2] in held[0].split(": ")[1].split()
    mild = [line for line in block.splitlines() if line.startswith("  mild, alternates only: ")]
    assert all(strong[2] not in line.split() for line in mild)
    raw = {"groups": [{"activity": room["activity"], "part": room["part"], "members": strong, "alternates": []}]}
    groups, rejected = matchmaker.check_plan(raw, rooms, 5, index)
    assert [m["id"] for m in groups[0]["members"]] == strong[:2]
    assert strong[2] in groups[0]["alternates"]
    assert any(index[strong[2]]["name"] + " skipped a meetup without a word" in r for r in rejected)


def test_code_refuses_a_yes_to_week_five_of_a_beginner_class():
    # Dec 7 review (Example #122): a class that builds week to week is joined on its first night
    dance = dict(catalog.get("book-club"), id="line-dance", series=[["2026-11-04", "2026-12-16"], ["2027-01-06", "2027-02-10"]])
    day = datetime.date(2026, 12, 9)
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", kids_at_home=False, age=45,
                  likes=[{"tag": t, "weight": 3} for t in dance["tags"]])
    person["calendar"] = {day.isoformat(): ["evening"], "2027-01-06": ["evening"]}
    found = matchmaker.conflicts(person, dance, "evening", "7:15pm-8:30pm", day)
    assert any("would join a class that builds week to week mid-session (started 2026-11-04), next starts 2027-01-06" in c for c in found)
    later = matchmaker.conflicts(person, dance, "evening", "7:15pm-8:30pm", datetime.date(2027, 1, 6))
    assert not any("week to week" in c for c in later)
    enrolled = matchmaker.conflicts(dict(person, in_series=["line-dance"]), dance, "evening", "7:15pm-8:30pm", day)
    assert not any("week to week" in c for c in enrolled)


def test_the_browser_copy_refuses_a_mid_session_yes_too():
    js = open("src/web/run-clawnly.js").read()
    assert "var joining = midSeries(p, a, iso);" in js and "if (joining) return { score: 0, why: joining };" in js
    assert "would join a class that builds week to week \" + joining + \"; new people start on a first night." in js


def test_code_refuses_a_yes_to_someone_elses_club_meetup():
    # Dec 9 review (Example #136): a private club's hike is for its members, not three strangers
    hike = dict(catalog.get("book-club"), id="wow-hike", club="Women Outdoor Warriors")
    day = datetime.date(2026, 12, 15)
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", kids_at_home=False, age=45,
                  likes=[{"tag": t, "weight": 3} for t in hike["tags"]])
    person["calendar"] = {day.isoformat(): ["afternoon", "evening"]}
    found = matchmaker.conflicts(person, hike, "evening", "6pm-7pm", day)
    assert any("isn't a member, and it's a members-only meetup of Women Outdoor Warriors (join the club first)." in c for c in found)
    joined = matchmaker.conflicts(dict(person, clubs=["Women Outdoor Warriors"]), hike, "evening", "6pm-7pm", day)
    assert not any("members-only" in c for c in joined)


def test_the_browser_copy_refuses_a_club_meetup_yes_too():
    js = open("src/web/run-clawnly.js").read()
    assert "var priv = membersOnly(p, a);" in js and "if (priv) return { score: 0, why: priv };" in js
    assert "\" isn't a member, and it's a \" + priv.slice(0, priv.indexOf(\" (not a member)\")) + \" (join the club first).\"" in js


def _open_gym():
    # Example #142: pickleball open gym, Friday, December 18, 8-10pm, free, all levels.
    # Players rotate in and out and play with whoever is there.
    return {"id": "open-gym", "name": "Pickleball open gym", "where": "Issaquah", "tags": ["pickleball"],
            "traits": [], "days": [4], "parts": ["evening"], "months": catalog.ALL_YEAR, "cost": "free",
            "outdoor": False, "fixed": {"evening": "8pm-10pm"}, "dropin": {}, "family": False, "home": False,
            "format": "together", "team": None, "once": False, "min_age": None, "series": None, "club": None,
            "rotate": 4}


def test_rotating_open_play_needs_one_full_court():
    # Dec 10 review (Example #142): three strangers at rotating open play spend the night on
    # different courts. Code keeps a group only when it fills one court (4) that can stay together.
    gym = _open_gym()
    assert catalog.court_size(gym) == 4 and catalog.group_max(gym) == 4
    assert catalog.court_size({"rotate": 1}) is None and catalog.court_size({"rotate": True}) is None
    assert catalog.court_size({"rotate": 6}) is None and catalog.court_size({}) is None
    assert all(catalog.court_size(a) is None for a in catalog.ACTIVITIES)
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", likes=[{"tag": "pickleball", "weight": 3}])
    ids = ["a", "b", "c", "d", "e"]
    people = {i: dict(person, id=i, name=i.upper() + ". Test") for i in ids}
    room = {"activity": "open-gym", "part": "evening", "candidates": [{"id": i, "score": 3} for i in ids]}
    import matchmaker as mm
    # catalog.get looks up ACTIVITIES, so register the gym for this check
    saved = catalog.ACTIVITIES
    catalog.ACTIVITIES = list(saved) + [gym]
    try:
        assert "ROTATING OPEN PLAY" in mm._plan_payload([room], people)
        trio = {"groups": [{"activity": "open-gym", "part": "evening", "members": ["a", "b", "c"], "time": "8pm-10pm"}]}
        groups, rejected = mm.check_plan(trio, [room], 5, people)
        assert groups == []
        assert any("one full court of 4" in r for r in rejected)
        four = {"groups": [{"activity": "open-gym", "part": "evening", "members": ids, "time": "8pm-10pm"}]}
        groups, rejected = mm.check_plan(four, [room], 5, people)
        assert [m["id"] for m in groups[0]["members"]] == ["a", "b", "c", "d"]
        assert groups[0]["alternates"] == ["e"]
    finally:
        catalog.ACTIVITIES = saved


def test_the_code_only_preview_skips_a_rotating_court_that_cannot_be_filled():
    day = datetime.date(2026, 12, 18)  # Friday
    gym = _open_gym()
    person = dict(town()[0], avoid=[], dislikes=[], budget="any", paused_until=None,
                  likes=[{"tag": "pickleball", "weight": 3}], calendar={day.isoformat(): ["evening"]})
    saved = catalog.ACTIVITIES
    catalog.ACTIVITIES = list(saved) + [gym]
    try:
        three = [dict(person, id="p" + str(i)) for i in range(3)]
        assert demand.propose_groups(three, [gym], day)["groups"] == []
        four = [dict(person, id="p" + str(i)) for i in range(5)]
        groups = demand.propose_groups(four, [gym], day)["groups"]
        assert len(groups) == 1 and len(groups[0]["members"]) == 4
    finally:
        catalog.ACTIVITIES = saved


def test_the_browser_copy_sizes_a_rotating_court_the_same_way():
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    js = open("src/web/run-clawnly.js").read()
    start = js.index("  function meetsTogether(a)")
    end = js.index("  function fit(p, a, iso, part) {")
    script = "var DATA = {groupMin: 2, groupMax: 5};\n" + js[start:end] + """
var out = [courtSize({rotate: 4}), courtSize({}), courtSize({rotate: 1}), courtSize({rotate: true}),
  groupMaxFor({rotate: 4}), groupMaxFor({team: 4}), groupMaxFor({})];
console.log(JSON.stringify(out));
"""
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    import json
    assert json.loads(done.stdout) == [4, None, None, None, 4, 4, 5]
    assert "rotating open play needs one full court of" in js
