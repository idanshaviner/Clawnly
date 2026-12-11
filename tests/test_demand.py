"""Tests for demand.py -- the break room: common ground found in code."""

import datetime

import catalog
import demand
import population

SUNDAY = datetime.date(2026, 9, 27)


def person(**over):
    p = {"id": "x1", "name": "X", "neighborhood": "Black Diamond, WA", "budget": "any",
         "likes": [{"tag": "kayaking", "weight": 3}], "dislikes": [], "avoid": [],
         "calendar": {SUNDAY.isoformat(): ["morning", "afternoon"]}}
    p.update(over)
    return p


def test_fit_scores_a_keen_free_person():
    kayak = catalog.get("sawyer-paddle")
    score, why_not = demand.fit(person(), kayak, SUNDAY, "afternoon")
    assert why_not is None and score == 3   # loves kayaking


def test_fit_says_why_not():
    kayak = catalog.get("sawyer-paddle")
    assert demand.fit(person(calendar={}), kayak, SUNDAY, "afternoon")[1] == "busy"
    assert demand.fit(person(budget="free"), kayak, SUNDAY, "afternoon")[1] == "over budget"
    assert demand.fit(person(dislikes=["kayaking"]), kayak, SUNDAY, "afternoon")[1] == "dislikes kayaking"
    assert demand.fit(person(avoid=["early_mornings"]), kayak, SUNDAY, "morning")[1] == "avoids early_mornings"
    assert demand.fit(person(), kayak, datetime.date(2027, 1, 10), "afternoon")[1] == "out of season"
    assert demand.fit(person(likes=[{"tag": "chess", "weight": 3}]), kayak, SUNDAY, "afternoon")[1] == "not interested"
    assert demand.fit(person(), kayak, SUNDAY, "evening")[1] == "not running then"


def test_groups_respect_sizes_and_nobody_is_booked_twice():
    people = population.generate(200, seed=7, start=SUNDAY)
    result = demand.propose_groups(people, catalog.ACTIVITIES, SUNDAY)
    assert len(result["groups"]) > 0
    seen = set()
    for g in result["groups"]:
        activity = catalog.get(g["activity"])
        assert 2 <= len(g["members"]) <= 5
        for m in g["members"]:
            assert m["id"] not in seen
            seen.add(m["id"])
            p = next(x for x in people if x["id"] == m["id"])
            assert demand.fit(p, activity, SUNDAY, g["part"])[1] is None
    assert len(seen) + len(result["unplaced"]) == 200


def test_the_break_room_is_deterministic():
    people = population.generate(200, seed=7, start=SUNDAY)
    assert demand.propose_groups(people, catalog.ACTIVITIES, SUNDAY) == demand.propose_groups(people, catalog.ACTIVITIES, SUNDAY)


def test_one_person_is_not_a_group_but_two_are():
    kayak = catalog.get("sawyer-paddle")
    one = [person(id="a")]
    result = demand.propose_groups(one, [kayak], SUNDAY)
    assert result["groups"] == [] and result["slots_that_could_run"] == 0
    two = one + [person(id="b")]
    assert len(demand.propose_groups(two, [kayak], SUNDAY)["groups"]) == 1


def test_a_crowd_is_split_into_small_groups_across_the_day():
    kayak = catalog.get("sawyer-paddle")
    eight = [person(id="p" + str(i)) for i in range(8)]   # all free morning and afternoon
    groups = demand.propose_groups(eight, [kayak], SUNDAY)["groups"]
    assert [len(g["members"]) for g in groups] == [5, 3]
    assert {g["part"] for g in groups} == {"morning", "afternoon"}


def test_equal_keenness_is_not_settled_by_id_order():
    # id order used to give the earliest ids more groups; ties now follow a per-day draw
    kayak = catalog.get("sawyer-paddle")
    six = [person(id="p" + str(i)) for i in range(6)]   # all equally keen and free
    first_pick = set()
    for d in range(10):
        day = SUNDAY + datetime.timedelta(days=d)   # kayaking runs every day through October
        crowd = [dict(p, calendar={day.isoformat(): ["afternoon"]}) for p in six]
        room = demand.break_room(crowd, [kayak], day)[0]
        first_pick.add(room["candidates"][0]["id"])
    assert len(first_pick) > 1


def test_the_tie_order_is_reproducible_and_ignores_input_order():
    people = population.generate(200, seed=7, start=SUNDAY)
    shuffled = list(reversed(people))
    assert demand.break_room(people, catalog.ACTIVITIES, SUNDAY) == demand.break_room(shuffled, catalog.ACTIVITIES, SUNDAY)
    assert demand.tie_order(SUNDAY, "e001") == demand.tie_order(SUNDAY, "e001")
    # the same FNV-1a value src/web/run-clawnly.js computes for this day and id
    assert demand.tie_order(datetime.date(2026, 10, 28), "e001") == 1893869886


def test_a_late_real_event_keeps_late_night_avoiders_out_of_the_break_room():
    # trivia runs 7pm-9pm and the Kraken night 7pm-9:30pm: both late, even though neither is tagged late
    wednesday = datetime.date(2026, 11, 11)
    trivia = catalog.get("trivia")
    assert "late_nights" not in trivia["traits"]
    fan = person(likes=[{"tag": "trivia", "weight": 2}], calendar={wednesday.isoformat(): ["evening"]})
    assert demand.fit(fan, trivia, wednesday, "evening")[1] is None
    stranger = person(likes=[], avoid=["late_nights"], calendar={wednesday.isoformat(): ["evening"]})
    assert demand.fit(stranger, trivia, wednesday, "evening")[1] == "avoids late_nights"
    # Nov 13 review (Example #19, Idan): someone only up for it is asked about the late end too
    fan["likes"] = [{"tag": "trivia", "weight": 1}]
    fan["avoid"] = ["late_nights"]
    assert demand.fit(fan, trivia, wednesday, "evening")[1] is None
    assert demand.time_traits(catalog.get("kraken"), "evening") == ["late_nights"]


def test_time_traits_read_only_a_fixed_time():
    assert demand.time_traits(catalog.get("book-club"), "evening") == []        # no fixed time
    assert demand.time_traits(catalog.get("little-league"), "evening") == []    # 6pm-8pm ends before 9pm
    assert demand.time_traits(catalog.get("trail-cleanup"), "morning") == []    # 9am start is not early
    early = dict(catalog.get("trail-cleanup"), fixed={"morning": "8am-11am"})
    assert demand.time_traits(early, "morning") == ["early_mornings"]


def test_someone_who_loves_it_stays_in_the_room_for_a_late_real_event():
    # Nov 12 review (Example #13): a hockey lover who usually avoids late nights is asked, not counted out
    wednesday = datetime.date(2026, 11, 11)
    trivia = catalog.get("trivia")
    lover = person(likes=[{"tag": "trivia", "weight": 3}], avoid=["late_nights"],
                   calendar={wednesday.isoformat(): ["evening"]})
    assert demand.fit(lover, trivia, wednesday, "evening")[1] is None
    # a tagged trait or the outdoor-morning guess is still a hard no, even for a lover
    kayak = catalog.get("sawyer-paddle")
    assert demand.fit(person(avoid=["early_mornings"]), kayak, SUNDAY, "morning")[1] == "avoids early_mornings"


def test_a_family_outing_costs_a_parent_a_ticket_per_kid():
    # Nov 16 review (Example #31): $65 a head was read as one ticket for a parent and a child.
    # A family outing priced per person costs a parent with kids at home more than one ticket.
    swim = catalog.get("family-swim")
    assert swim["family"] and swim["cost"] == "low"
    swimmer = person(likes=[{"tag": "swimming", "weight": 3}])
    parent = dict(swimmer, kids_at_home=True)
    assert demand.cost_for(swimmer, swim) == "low"
    assert demand.cost_for(parent, swim) == "mid"
    assert demand.fit(dict(parent, budget="low"), swim, SUNDAY, "afternoon")[1] == "over budget"
    assert demand.fit(dict(swimmer, budget="low"), swim, SUNDAY, "afternoon")[1] is None
    assert demand.fit(dict(parent, budget="any"), swim, SUNDAY, "afternoon")[1] is None
    # a free family event stays free, and a grown-ups' outing isn't priced for the kids
    assert demand.cost_for(parent, dict(swim, cost="free")) == "free"
    assert demand.cost_for(parent, catalog.get("cribbage")) == "low"


def test_a_pause_keeps_someone_out_of_every_room_until_the_date():
    # Nov 20 review (Example #59): "swamped with work until January" is a pause, not a no and not
    # a maybe, so code offers nothing before then, and the person is back in play on the date
    kayak = catalog.get("sawyer-paddle")
    paused = person(paused_until="2026-10-01")
    assert demand.fit(paused, kayak, SUNDAY, "afternoon") == (0, "paused until 2026-10-01")
    assert demand.paused_until(paused, SUNDAY) == "2026-10-01"
    back = datetime.date(2026, 10, 4)
    paused["calendar"] = {back.isoformat(): ["afternoon"]}
    assert demand.paused_until(paused, back) is None
    assert demand.fit(paused, kayak, back, "afternoon")[1] is None
    assert demand.fit(person(paused_until=""), kayak, SUNDAY, "afternoon")[1] is None


def test_a_paused_neighbor_is_never_proposed_while_the_rest_of_the_town_is_unchanged():
    people = population.generate(200, seed=7, start=SUNDAY)
    before = demand.propose_groups(people, catalog.ACTIVITIES, SUNDAY)
    busiest = before["groups"][0]["members"][0]["id"]
    for p in people:
        if p["id"] == busiest:
            p["paused_until"] = "2027-01-04"
    after = demand.propose_groups(people, catalog.ACTIVITIES, SUNDAY)
    placed = [m["id"] for g in after["groups"] for m in g["members"]]
    assert busiest not in placed and busiest in after["unplaced"]
    rooms = demand.break_room(people, catalog.ACTIVITIES, SUNDAY)
    assert not any(c["id"] == busiest for r in rooms for c in r["candidates"])


# Nov 24 review (Idan): each of these crashed the whole run; now each is no pause, logged once
BAD_PAUSES = ["January", "2027-1-4", "01/04/2027", "2027-02-30", "2027-01-04 junk", 20270104,
              ["2027-01-04"], True, ""]


def test_a_bad_pause_is_no_pause_and_never_stops_the_run(caplog):
    kayak = catalog.get("sawyer-paddle")
    i = 0
    while i < len(BAD_PAUSES):
        bad = person(id="bad" + str(i), paused_until=BAD_PAUSES[i])
        assert demand.pause_date(bad) is None
        assert demand.paused_until(bad, SUNDAY) is None
        assert demand.fit(bad, kayak, SUNDAY, "afternoon") == (3, None)
        i += 1
    # one warning per bad value, naming the person, however many activities fit checks
    messages = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(messages) == len(BAD_PAUSES) - 1   # an empty value is simply no pause, no warning
    assert "bad0" in messages[0] and "'January'" in messages[0]
    people = population.generate(40, seed=7, start=SUNDAY)
    people[0]["paused_until"] = "January"
    caplog.clear()
    demand.propose_groups(people, catalog.ACTIVITIES, SUNDAY)
    warned = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warned) == 1 and people[0]["id"] in warned[0].getMessage()


def test_a_clean_date_or_date_time_still_pauses_and_a_past_one_does_not():
    kayak = catalog.get("sawyer-paddle")
    future = person(paused_until="2027-01-04")
    assert demand.fit(future, kayak, SUNDAY, "afternoon") == (0, "paused until 2027-01-04")
    timed = person(paused_until="2027-01-04T09:00")
    assert demand.pause_date(timed) == datetime.date(2027, 1, 4)
    assert demand.fit(timed, kayak, SUNDAY, "afternoon") == (0, "paused until 2027-01-04")
    assert demand.pause_date(person(paused_until="2027-01-04T09:00:30")) == datetime.date(2027, 1, 4)
    past = person(paused_until="2026-09-01")
    assert demand.paused_until(past, SUNDAY) is None
    assert demand.fit(past, kayak, SUNDAY, "afternoon") == (3, None)


def _js_pause_dates(values):
    # run the browser copy's pauseDate on each value in node, so both copies are held to one rule
    import json
    import os
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    here = os.path.dirname(os.path.abspath(__file__))
    js = open(os.path.join(here, "..", "src", "web", "run-clawnly.js")).read()
    start = js.index("  var PAUSE_PATTERN")
    end = js.index("  var COST_LEVELS")
    script = (js[start:end] + "\nvar values = " + json.dumps(values) + ";\n" +
              "var out = []; for (var i = 0; i < values.length; i++) {\n" +
              "  var p = { id: 'p' + i, paused_until: values[i] };\n" +
              "  out.push([pauseDate(p), pausedUntil(p, '2026-09-27')]); }\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


def test_the_browser_copy_reads_every_pause_the_same_way():
    values = BAD_PAUSES + [None, "2027-01-04", "2027-01-04T09:00", "2027-01-04T09:00:30", "2026-09-01"]
    found = _js_pause_dates(values)
    i = 0
    while i < len(values):
        p = person(paused_until=values[i])
        date = demand.pause_date(p)
        expected = None
        if date is not None:
            expected = date.isoformat()
        assert found[i] == [expected, demand.paused_until(p, SUNDAY)], values[i]
        i += 1


# Nov 25: what writes the pause date (Review #17, from Idan's question on PR #17). The agent turns
# what someone said into a date; anything unclear is None, so the agent asks instead of guessing.
NOV20 = datetime.date(2026, 11, 20)


def test_a_month_with_no_day_means_the_first_of_that_month():
    assert demand.pause_from_words("I'm swamped with work until January", NOV20) == "2027-01-01"
    assert demand.pause_from_words("busy till Feb", NOV20) == "2027-02-01"
    assert demand.pause_from_words("until early January", NOV20) == "2027-01-01"
    assert demand.pause_from_words("until December", NOV20) == "2026-12-01"


def test_a_day_is_kept_and_a_past_day_means_next_year():
    assert demand.pause_from_words("travelling until Jan 15", NOV20) == "2027-01-15"
    assert demand.pause_from_words("out until December 3rd", NOV20) == "2026-12-03"
    assert demand.pause_from_words("out until November 10", NOV20) == "2027-11-10"
    assert demand.pause_from_words("until January 4, 2027", NOV20) == "2027-01-04"
    assert demand.pause_from_words("until mid-January", NOV20) == "2027-01-15"


def test_through_after_or_late_in_a_month_means_the_whole_month():
    assert demand.pause_from_words("slammed through January", NOV20) == "2027-02-01"
    assert demand.pause_from_words("let's talk after January", NOV20) == "2027-02-01"
    assert demand.pause_from_words("until late January", NOV20) == "2027-02-01"
    assert demand.pause_from_words("until the end of December", NOV20) == "2027-01-01"
    assert demand.pause_from_words("through November", NOV20) == "2026-12-01"


def test_vague_or_unreadable_words_set_no_pause_so_the_agent_asks():
    for words in ["after the holidays", "for a while", "until next month", "I may be busy",
                  "until November", "until February 30", "until January 4, 2025", "", None, 42]:
        assert demand.pause_from_words(words, NOV20) is None, words


def test_an_iso_date_in_the_words_is_used_when_it_is_still_ahead():
    assert demand.pause_from_words("paused until 2027-01-04", NOV20) == "2027-01-04"
    assert demand.pause_from_words("until 2026-11-01", NOV20) is None
    assert demand.pause_from_words("until 2027-13-01", NOV20) is None


def test_the_written_date_is_what_keeps_ben_out_until_january():
    # Example #59: Ben K. tells his agent on Nov 20 he's swamped until January
    ben = {"id": "ben", "paused_until": demand.pause_from_words("swamped with work until January", NOV20)}
    assert demand.paused_until(ben, datetime.date(2026, 12, 15)) == "2027-01-01"
    assert demand.paused_until(ben, datetime.date(2027, 1, 1)) is None


# Dec 3 review (Example #114): Clawnly is for neighbors who'll still be here. C5 is moving to
# Arizona in early January, so a monthly book group isn't built around her in December; a one-time
# event is still fine until the move, and after it she is out of everything.
def test_someone_moving_soon_is_kept_out_of_a_group_meant_to_keep_meeting():
    kayak = catalog.get("sawyer-paddle")
    leaving = person(moving_on="2026-11-01")   # 35 days after SUNDAY (Sep 27)
    assert demand.moving_date(leaving) == datetime.date(2026, 11, 1)
    assert demand.fit(leaving, kayak, SUNDAY, "afternoon") == (0, "moving away 2026-11-01")
    # a one-time event is still fine before the move
    once = dict(kayak, once=True)
    assert demand.fit(leaving, once, SUNDAY, "afternoon") == (3, None)
    # a move further out than about 8 weeks leaves time for a lasting group
    later = person(moving_on="2026-11-23")      # 57 days out
    assert demand.fit(later, kayak, SUNDAY, "afternoon") == (3, None)
    edge = person(moving_on="2026-11-22")       # 56 days out: still too soon
    assert demand.fit(edge, kayak, SUNDAY, "afternoon")[1] == "moving away 2026-11-22"
    # on or after the move day, they are gone, one-time event or not
    gone = person(moving_on="2026-09-27")
    assert demand.fit(gone, once, SUNDAY, "afternoon") == (0, "moved away 2026-09-27")
    assert demand.fit(person(moving_on="2026-09-01"), kayak, SUNDAY, "afternoon")[1] == "moved away 2026-09-01"
    # a pause is checked first, so the stated reason stays the pause
    both = person(paused_until="2026-10-10", moving_on="2026-10-20")
    assert demand.fit(both, kayak, SUNDAY, "afternoon")[1] == "paused until 2026-10-10"


def test_a_bad_moving_date_is_not_moving_and_logged_once(caplog):
    kayak = catalog.get("sawyer-paddle")
    for bad in ["early January", "01/04/2027", 20270104, ["2027-01-04"], True, "", None]:
        p = person(id="mv-" + repr(bad), moving_on=bad)
        assert demand.moving_date(p) is None
        assert demand.fit(p, kayak, SUNDAY, "afternoon") == (3, None)
    caplog.clear()
    odd = person(id="mv-odd", moving_on="Arizona")
    demand.fit(odd, kayak, SUNDAY, "afternoon")
    demand.fit(odd, kayak, SUNDAY, "afternoon")
    warned = [r for r in caplog.records if r.levelname == "WARNING" and "mv-odd" in r.getMessage()]
    assert len(warned) == 1 and "moving_on" in warned[0].getMessage()


def test_a_neighbor_moving_soon_is_never_proposed_for_a_recurring_group():
    people = population.generate(200, seed=7, start=SUNDAY)
    before = demand.propose_groups(people, catalog.ACTIVITIES, SUNDAY)
    keen = before["groups"][0]["members"][0]["id"]
    for p in people:
        if p["id"] == keen:
            p["moving_on"] = "2026-10-15"
    after = demand.propose_groups(people, catalog.ACTIVITIES, SUNDAY)
    placed = [m["id"] for g in after["groups"] for m in g["members"]]
    assert keen not in placed and keen in after["unplaced"]
    # nobody else's matching changes because of one person's move: everyone else is still
    # offered the same rooms
    rooms_before = demand.break_room([p for p in people if p["id"] != keen], catalog.ACTIVITIES, SUNDAY)
    rooms_after = demand.break_room(people, catalog.ACTIVITIES, SUNDAY)
    assert not any(c["id"] == keen for r in rooms_after for c in r["candidates"])
    assert rooms_before == rooms_after
    # the catalog marks nothing one-time by default
    assert all(a["once"] is False for a in catalog.ACTIVITIES)


def _js_moving(cases):
    # run the browser copy's movingAway in node on [moving_on, once, iso] cases
    import json
    import os
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    here = os.path.dirname(os.path.abspath(__file__))
    js = open(os.path.join(here, "..", "src", "web", "run-clawnly.js")).read()
    start = js.index("  var PAUSE_PATTERN")
    end = js.index("  var COST_LEVELS")
    script = (js[start:end] + "\nvar cases = " + json.dumps(cases) + ";\n" +
              "var out = []; for (var i = 0; i < cases.length; i++) {\n" +
              "  var p = { id: 'm' + i, moving_on: cases[i][0] };\n" +
              "  out.push(movingAway(p, { once: cases[i][1] }, cases[i][2])); }\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


def test_the_browser_copy_reads_a_move_the_same_way():
    cases = []
    for leaving in ["2026-11-01", "2026-11-22", "2026-11-23", "2026-09-27", "2026-09-01",
                    "2027-01-04T09:00", "early January", "2027-02-30", None, ""]:
        for once in [False, True]:
            for day in ["2026-09-27", "2026-12-31", "2027-01-03"]:
                cases.append([leaving, once, day])
    found = _js_moving(cases)
    i = 0
    while i < len(cases):
        leaving, once, day = cases[i]
        expected = demand.moving_away(person(id="m" + str(i), moving_on=leaving), {"once": once},
                                      datetime.date.fromisoformat(day))
        assert found[i] == expected, cases[i]
        i += 1


def test_a_venue_age_limit_is_a_hard_rule_like_an_avoid():
    # Dec 4 review (Example #119): Farrelli's Maple Valley plays trivia in the bar, which is 21+, so
    # a 20-year-old trivia lover is turned away at the door; at 21 she's in. Code never seats her.
    trivia = catalog.get("trivia")
    wed = datetime.date(2026, 12, 9)
    fan = person(likes=[{"tag": "trivia", "weight": 3}], calendar={wed.isoformat(): ["evening"]})
    assert demand.fit(dict(fan, age=20), trivia, wed, "evening") == (0, "under 21 (the venue is 21+)")
    assert demand.fit(dict(fan, age=21), trivia, wed, "evening") == (3, None)
    # an all-ages activity has no limit, and a profile without an age isn't guessed at
    assert demand.too_young(dict(fan, age=15), catalog.get("book-club")) is None
    assert demand.too_young(fan, trivia) is None
    # the limit comes from each venue's own listing, never from a craft_beer tag
    limited = sorted(a["id"] for a in catalog.ACTIVITIES if catalog.age_limit(a) is not None)
    assert limited == ["trivia"]
    assert catalog.age_limit(catalog.get("big-block")) is None
    assert catalog.age_limit(dict(trivia, min_age="18")) == 18


def test_nobody_under_a_venue_limit_is_proposed_for_it():
    people = population.generate(300, seed=7, start=SUNDAY)
    wed = SUNDAY + datetime.timedelta(days=3)
    young = 0
    for p in people:
        if p["age"] < 21:
            young += 1
            p["likes"] = [{"tag": "trivia", "weight": 3}]
            p["calendar"][wed.isoformat()] = ["evening"]
    assert young > 0
    rooms = demand.break_room(people, catalog.ACTIVITIES, wed)
    by_id = {p["id"]: p for p in people}
    for r in rooms:
        if r["activity"] == "trivia":
            assert all(by_id[c["id"]]["age"] >= 21 for c in r["candidates"])
    result = demand.propose_groups(people, catalog.ACTIVITIES, wed)
    for g in result["groups"]:
        if g["activity"] == "trivia":
            assert all(by_id[m["id"]]["age"] >= 21 for m in g["members"])


def test_the_browser_copy_reads_an_age_limit_the_same_way():
    import json
    import os
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    here = os.path.dirname(os.path.abspath(__file__))
    js = open(os.path.join(here, "..", "src", "web", "run-clawnly.js")).read()
    start = js.index("  function ageLimit")
    end = js.index("  var COST_LEVELS")
    cases = [[20, 21], [21, 21], [17, 18], [40, None], [None, 21], [20, "21"]]
    script = (js[start:end] + "\nvar cases = " + json.dumps(cases) + ";\n" +
              "var out = []; for (var i = 0; i < cases.length; i++) {\n" +
              "  out.push(tooYoung({ age: cases[i][0] }, { min_age: cases[i][1] })); }\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    found = json.loads(done.stdout)
    expected = [demand.too_young({"age": a}, {"min_age": m}) for a, m in cases]
    assert found == expected
    assert expected[0] == "under 21 (the venue is 21+)" and expected[1] is None


def test_a_silent_no_show_is_an_alternate_until_they_answer():
    # Dec 7 review (Example #125): M6 said yes to two November meetups and skipped both without a
    # word. Not a strike, not a yes: he stays in the room (he can be an alternate) but code never
    # seats him as a member, so the two who show up aren't stood up. Answering clears it.
    assert demand.no_show_hold(person()) is None
    assert demand.no_show_hold(person(silent_no_shows=0)) is None
    assert demand.no_show_hold(person(silent_no_shows=2)) == "skipped 2 meetups without a word, waiting on their check-in"
    assert demand.no_show_hold(person(silent_no_shows=1)) == "skipped 1 meetup without a word, waiting on their check-in"
    assert demand.no_show_hold(person(silent_no_shows="soon")) is None
    kayak = catalog.get("sawyer-paddle")
    fans = [person(id="m6", silent_no_shows=2), person(id="n6"), person(id="o6"), person(id="p6")]
    room = [r for r in demand.break_room(fans, [kayak], SUNDAY) if r["part"] == "afternoon"][0]
    assert "m6" in [c["id"] for c in room["candidates"]]
    result = demand.propose_groups(fans, [kayak], SUNDAY)
    seated = [m["id"] for g in result["groups"] for m in g["members"]]
    assert "m6" not in seated and "m6" in result["unplaced"]
    assert sorted(seated) == ["n6", "o6", "p6"]
    # once he answers his agent's check-in, the count goes back to 0 and he's a member again
    fans[0]["silent_no_shows"] = 0
    result = demand.propose_groups(fans, [kayak], SUNDAY)
    assert "m6" in [m["id"] for g in result["groups"] for m in g["members"]]


def test_the_browser_copy_holds_a_silent_no_show_the_same_way():
    import json
    import os
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    here = os.path.dirname(os.path.abspath(__file__))
    js = open(os.path.join(here, "..", "src", "web", "run-clawnly.js")).read()
    start = js.index("  function noShowHold")
    end = js.index("  function splitRoom")
    cases = [0, 1, 2, None, "3", "x"]
    script = (js[start:end] + "\nvar cases = " + json.dumps(cases) + ";\n" +
              "var out = []; for (var i = 0; i < cases.length; i++) {\n" +
              "  out.push(noShowHold({ silent_no_shows: cases[i] })); }\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    assert json.loads(done.stdout) == [demand.no_show_hold({"silent_no_shows": c}) for c in cases]


def _line_dance():
    # Example #122: Beginner Line Dance Lessons at The Danish Hall, Enumclaw, Wednesdays 7:15pm,
    # a 6-week session Nov 4 - Dec 16; the next session's dates here are made up for the test
    wed = [2]
    return {"id": "line-dance", "name": "Beginner line dance lessons", "tags": ["crafts"], "traits": [],
            "days": wed, "parts": ["evening"], "months": catalog.ALL_YEAR, "cost": "free", "outdoor": False,
            "fixed": {"evening": "7:15pm-8:30pm"}, "dropin": {}, "family": False, "home": False,
            "format": "together", "team": None, "once": False, "min_age": None,
            "series": [["2027-01-06", "2027-02-10"], ["2026-11-04", "2026-12-16"]]}


def test_a_class_that_builds_week_to_week_is_joined_on_its_first_night(monkeypatch):
    # Dec 7 review (Example #122): three neighbors who've never line danced are sent to week 5 of 6,
    # where everyone else knows the dances. Code holds new people for a session's first night.
    dance = _line_dance()
    first, week5 = datetime.date(2026, 11, 4), datetime.date(2026, 12, 9)
    nxt, gap = datetime.date(2027, 1, 6), datetime.date(2026, 12, 30)
    assert [s[0].isoformat() for s in catalog.sessions(dance)] == ["2026-11-04", "2027-01-06"]
    newbie = person(likes=[{"tag": "crafts", "weight": 3}],
                    calendar={d.isoformat(): ["evening"] for d in (first, week5, nxt, gap)})
    assert demand.fit(newbie, dance, first, "evening") == (3, None)
    assert demand.fit(newbie, dance, week5, "evening") == (0, "mid-session (started 2026-11-04), next starts 2027-01-06")
    assert demand.fit(newbie, dance, gap, "evening") == (0, "between sessions, next starts 2027-01-06")
    assert demand.fit(newbie, dance, nxt, "evening") == (3, None)
    # someone already taking this session can still be seated any week
    assert demand.fit(dict(newbie, in_series=["line-dance"]), dance, week5, "evening") == (3, None)
    # the last session's middle has no next first night; after the last session nothing runs
    assert demand.mid_series(newbie, dance, datetime.date(2027, 1, 20)) == "mid-session (started 2027-01-06), no next session listed"
    assert demand.mid_series(newbie, dance, datetime.date(2027, 3, 3)) == "no session listed"
    # not a series, or an unreadable one, changes nothing
    assert demand.mid_series(newbie, dict(dance, series=None), week5) is None
    assert catalog.sessions(dict(dance, series=[["soon", "later"], ["2026-12-20", "2026-12-01"]])) == []
    assert all(not catalog.sessions(a) for a in catalog.ACTIVITIES)
    # a break room on week 5 has nobody new in it, so no group is proposed
    monkeypatch.setattr(catalog, "ACTIVITIES", catalog.ACTIVITIES + [dance])
    people = [dict(newbie, id="c6"), dict(newbie, id="d6"), dict(newbie, id="e6")]
    assert demand.propose_groups(people, [dance], week5)["groups"] == []
    assert len(demand.propose_groups(people, [dance], nxt)["groups"]) == 1


def test_the_browser_copy_holds_beginners_for_a_first_night_the_same_way():
    import json
    import os
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    here = os.path.dirname(os.path.abspath(__file__))
    js = open(os.path.join(here, "..", "src", "web", "run-clawnly.js")).read()
    start = js.index("  var ISO_DAY")
    end = js.index("  var COST_LEVELS")
    dance = _line_dance()
    odd = [["soon", "later"], ["2026-12-20", "2026-12-01"], ["2026-11-04"], None, ["2026-12-01", "2026-12-31"]]
    cases = [[[], "2026-11-04", dance["series"]], [[], "2026-12-09", dance["series"]],
             [["line-dance"], "2026-12-09", dance["series"]], [[], "2026-12-30", dance["series"]],
             [[], "2027-01-20", dance["series"]], [[], "2027-03-03", dance["series"]],
             [[], "2026-12-09", None], [[], "2026-12-09", odd], [[], "2026-12-01", odd]]
    script = ("function has(list, item) { return list.indexOf(item) !== -1; }\n" + js[start:end] +
              "\nvar cases = " + json.dumps(cases) + ";\n" +
              "var out = []; for (var i = 0; i < cases.length; i++) {\n" +
              "  out.push(midSeries({ in_series: cases[i][0] }, { id: 'line-dance', series: cases[i][2] }, cases[i][1])); }\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    expected = [demand.mid_series({"in_series": c[0]}, {"id": "line-dance", "series": c[2]},
                                  datetime.date.fromisoformat(c[1])) for c in cases]
    assert json.loads(done.stdout) == expected
    assert expected[0] is None and expected[1].startswith("mid-session") and expected[2] is None


def _club_hike():
    # Example #136: a Women Outdoor Warriors (WOW) hike on the Ridge Loop Trail, posted on Meetup,
    # Tuesday, December 15, 3-4:30pm. WOW asks new members to join, charges dues and shows the
    # location only to members, so it's the club's meetup, not a public event.
    tue = [1]
    return {"id": "wow-hike", "name": "Ridge Loop Trail hike", "tags": ["hiking"], "traits": [],
            "days": tue, "parts": ["afternoon"], "months": catalog.ALL_YEAR, "cost": "free", "outdoor": True,
            "fixed": {"afternoon": "3pm-4:30pm"}, "dropin": {}, "family": False, "home": False,
            "format": "together", "team": None, "once": False, "min_age": None, "series": None,
            "club": "Women Outdoor Warriors"}


def test_someone_elses_club_meetup_is_not_a_public_event(monkeypatch):
    # Dec 9 review (Example #136): three hikers who've never met are sent to a private club's hike.
    # Code seats only the club's own members; everyone else gets a public hike instead.
    hike = _club_hike()
    tue = datetime.date(2026, 12, 15)
    hiker = person(likes=[{"tag": "hiking", "weight": 3}], calendar={tue.isoformat(): ["afternoon"]})
    why = "members-only meetup of Women Outdoor Warriors (not a member)"
    assert demand.fit(hiker, hike, tue, "afternoon") == (0, why)
    assert demand.fit(dict(hiker, clubs=["women outdoor  warriors"]), hike, tue, "afternoon") == (3, None)
    assert demand.members_only(dict(hiker, clubs="Women Outdoor Warriors"), hike) is None
    assert demand.members_only(dict(hiker, clubs=["Book Club"]), hike) == why
    # open to the public (no club, or a blank one) changes nothing, and today's catalog has no club meetups
    assert demand.members_only(hiker, dict(hike, club=None)) is None
    assert demand.members_only(hiker, dict(hike, club="  ")) is None
    assert all(catalog.club(a) is None for a in catalog.ACTIVITIES)
    # a break room for the club hike holds only members, so three strangers are never sent
    monkeypatch.setattr(catalog, "ACTIVITIES", catalog.ACTIVITIES + [hike])
    people = [dict(hiker, id="k8"), dict(hiker, id="l8"), dict(hiker, id="m8")]
    assert demand.propose_groups(people, [hike], tue)["groups"] == []
    members = [dict(p, clubs=["Women Outdoor Warriors"]) for p in people]
    assert len(demand.propose_groups(members, [hike], tue)["groups"]) == 1


def test_the_browser_copy_keeps_club_meetups_for_members_the_same_way():
    import json
    import os
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    here = os.path.dirname(os.path.abspath(__file__))
    js = open(os.path.join(here, "..", "src", "web", "run-clawnly.js")).read()
    start = js.index("  function clubName")
    end = js.index("  var COST_LEVELS")
    cases = [[None, "Women Outdoor Warriors"], [[], "Women Outdoor Warriors"],
             [["women outdoor  warriors"], "Women Outdoor Warriors"], ["Women Outdoor Warriors", "Women Outdoor Warriors"],
             [["Book Club", 7], "Women Outdoor Warriors"], [[], None], [[], "  "], [[], 5], [["X"], " X "]]
    script = (js[start:end] + "\nvar cases = " + json.dumps(cases) + ";\n" +
              "var out = []; for (var i = 0; i < cases.length; i++) {\n" +
              "  out.push(membersOnly({ clubs: cases[i][0] }, { club: cases[i][1] })); }\n" +
              "process.stdout.write(JSON.stringify(out));\n")
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    expected = [demand.members_only({"clubs": c[0]}, {"club": c[1]}) for c in cases]
    assert json.loads(done.stdout) == expected
    assert expected[1].startswith("members-only") and expected[2] is None and expected[5] is None
