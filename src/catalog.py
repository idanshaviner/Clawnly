"""The things to do in a neighborhood: the menu the orchestrator plans from.

38 things to do in and around Black Diamond, WA, for the pilot. The places and
recurring events are real (Lake Sawyer Regional Park and its dock concerts, the
Black Diamond Historical Museum, Black Diamond Bakery, Flaming Geyser State
Park, the Green River Gorge, the Franklin ghost town trail, The Vault Taphouse,
Lumber House, Big Block Brewery, Lake Wilderness Golf Course, the Maple Valley
Farmers Market, ...). Exact times, prices and seasons are estimates for
simulation, not a published schedule -- check before telling a real person.

Each activity:
  id, name, neighborhood, where
  tags       -- which interests it serves (people's likes use the same words)
  traits     -- what some people avoid about it (crowds, early mornings, ...)
  days       -- weekdays it can run, 0 = Monday .. 6 = Sunday
  parts      -- day parts it can run: morning / afternoon / evening
  months     -- months of the year it runs, 1..12 (summer-only things are summer-only)
  cost       -- "free", "low" or "mid"
  outdoor    -- weather-dependent
  fixed      -- for real events (games, concerts, a work party): the time it
                actually happens, per day part. A group meets then; the
                matchmaker can't move it.
  dropin     -- for real drop-in events (a market, an open house): the hours it's
                open, per day part. Being open isn't a meeting time, so the
                matchmaker sets one meeting time (and place) inside the window,
                or people come and go without meeting (Nov 13 review, Example #30).
  family     -- a family outing priced per person: kids come along and each one
                pays too, so a parent's real cost is a few tickets, not one
                (Nov 16 review, Example #31). demand.cost_for counts it.
  home       -- it happens at a neighbor's house (a game night, a garage workshop,
                a backyard). Strangers meet first in a public place, so the
                matchmaker is told to name a public spot nearby for a first meetup
                and save the home for a group that has met (Nov 20 review, Example #57).
  format     -- how people take part. "together" (the default) means the group shares one
                activity in one room. "one_at_a_time" is a help desk or a one-on-one session:
                each person waits their turn with a volunteer, so nobody meets (Dec 1 review,
                Example #98). "online" is a video class: everyone stays at their own kitchen
                table (Nov 30 review, Example #91). Only "together" ever gets a break room.
  team       -- for an event played in teams of a set size (a puzzle party in teams of four,
                pickleball doubles): the group is sized to one full team, so no stranger is
                added to fill it (Dec 1 review, Example #99). None means no set size.
  once       -- a one-time event (a holiday concert, a tree lighting), not something a group keeps
                coming back to. Someone moving away soon can still be seated at one until the
                move; a recurring activity is where a lasting group forms, so it waits for the
                neighbors who'll still be here (Dec 3 review, Example #114). False by default.
  min_age    -- the venue's legal age limit (a bar is 21+ in Washington): nobody younger gets a
                seat, not even with a parent, the same hard limit as an avoid (Dec 4 review,
                Example #119: a 20-year-old turned away at the door). None means all ages. It is
                read from each venue's own listing, never guessed from a craft_beer tag: Big
                Block's Black Diamond brewpub lists its events all-ages, while its Sammamish and
                Carnation taprooms list theirs 21+ (bigblockbrewery.com/events, Dec 2026).
  series     -- for a class that builds week to week (a 6-week beginner line dance session), the
                sessions as [first night, last night] ISO date pairs, read from the listing. New
                people join on a session's first night, not in week 5 when everyone else already
                knows the steps (Dec 7 review, Example #122). Between sessions it isn't running.
                Someone already taking that session (their profile's in_series lists the
                activity id) can still be seated any week. None means not a series.
  club       -- the name of a private club when the listing is that club's own meetup (members
                only: you ask to join, pay dues, and the location is shown only to members), like
                the Women Outdoor Warriors hike on Meetup (Dec 9 review, Example #136). Someone
                else's club meetup isn't a public event to send a group of strangers to, so only
                people whose profile's clubs lists that club are seated. None means open to the
                public.
  rotate     -- for rotating open play (a pickleball open gym where players rotate in and play
                with whoever is up next): the number of players who can keep one court, 4 for
                doubles. Three strangers spend the night on different courts and barely speak, so
                the group is one full court that keeps a court together (Dec 10 review, Example
                #142). None means people stay together.

SUNSET is roughly when it gets dark in Black Diamond in each month (local time, mid-month,
in hours: 16.25 is 4:15pm). In December it's dark by about 4:15pm, so "doesn't drive after dark"
and "outdoors in the evening" mean much more than in July (Nov 24 review, Examples #68 and #72).
WET_MONTHS are the months an outdoor evening is cold, dark and likely wet. The matchmaker puts
both in each break room it shows the AI; who that rules out stays the AI's judgment.

GROUP_MIN is the smallest group anywhere. GROUP_MAX is the biggest: it sizes the
code-only preview in demand.py, and the matchmaker keeps only the first GROUP_MAX
members of a group, because strangers meeting for the first time need a small
group to actually talk (Nov 18 review, Example #47).
"""

import datetime
import re

GROUP_MIN = 2
GROUP_MAX = 5

# how people take part in an activity (see "format" above); only TOGETHER is a meetup
TOGETHER = "together"
FORMATS = [TOGETHER, "one_at_a_time", "online"]

NEIGHBORHOOD = "Black Diamond, WA"

# about when it's dark, by month (Black Diamond, mid-month, rounded to a quarter hour)
SUNSET = {1: 16.75, 2: 17.5, 3: 19.25, 4: 20.0, 5: 20.5, 6: 21.0, 7: 21.0, 8: 20.5, 9: 19.5, 10: 18.25,
          11: 16.5, 12: 16.25}
WET_MONTHS = [11, 12, 1, 2, 3]

# where people live inside Black Diamond
AREAS = ["Ten Trails", "Lawson Hills", "Lake Sawyer", "Morgan Creek", "Downtown", "Black Diamond Ridge"]

DAY_PARTS = ["morning", "afternoon", "evening"]

TAGS = [
    "kayaking", "boating", "fishing", "swimming", "tubing", "picnics", "hiking", "photography",
    "history", "mountain_biking", "bmx", "basketball", "baseball", "golf", "pickleball", "running",
    "dog_walks", "birding", "yoga", "rc_planes", "watch_sports", "craft_beer", "dining", "live_music",
    "trivia", "coffee", "baking", "cooking", "board_games", "cards", "book_club", "crafts",
    "farmers_market", "gardening", "volunteering",
]

TRAITS = ["crowds", "early_mornings", "late_nights", "loud_places", "competitive", "spending_money", "long_drives"]

ALL_YEAR = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
SUMMER = [6, 7, 8, 9]
WARM = [5, 6, 7, 8, 9, 10]
EVERY_DAY = [0, 1, 2, 3, 4, 5, 6]
WEEKEND = [5, 6]


def _a(id, name, where, tags, traits, days, parts, months, cost, outdoor, fixed=None, dropin=None, family=False, home=False,
       format=TOGETHER, team=None, once=False, min_age=None, series=None, club=None, rotate=None):
    times = {}
    if fixed is not None:
        times = fixed
    window = {}
    if dropin is not None:
        window = dropin
    return {"id": id, "name": name, "neighborhood": NEIGHBORHOOD, "where": where, "tags": tags,
            "traits": traits, "days": days, "parts": parts, "months": months, "cost": cost, "outdoor": outdoor,
            "fixed": times, "dropin": window, "family": family, "home": home, "format": format, "team": team,
            "once": once, "min_age": min_age, "series": series, "club": club, "rotate": rotate}


ACTIVITIES = [
    # the lake
    _a("sawyer-paddle", "Paddle Lake Sawyer", "Lake Sawyer Regional Park boat launch",
       ["kayaking", "boating"], [], EVERY_DAY, ["morning", "afternoon"], WARM, "low", True),
    _a("sawyer-fishing", "Early fishing on Lake Sawyer", "Lake Sawyer Regional Park",
       ["fishing"], ["early_mornings"], EVERY_DAY, ["morning"], ALL_YEAR, "free", True),
    _a("sawyer-swim", "Swim and picnic at Lake Sawyer", "Lake Sawyer Regional Park beach",
       ["swimming", "picnics"], ["crowds"], EVERY_DAY, ["afternoon"], SUMMER, "free", True),
    _a("dock-concert", "Lake Sawyer Dock Concert", "Lake Sawyer (the summer dock concert series)",
       ["live_music", "boating", "picnics"], ["crowds"], [5], ["evening"], [7, 8], "free", True,
       {"evening": "6pm-8pm"}),
    # Covington Aquatic Center Family Swim (shallow end, kids with an adult in the water), weekends
    # 12-1pm, about $8 a person and under 4 free (covingtonwa.gov, Nov 2026)
    _a("family-swim", "Family swim with the kids", "Covington Aquatic Center, 18230 SE 240th St (Family Swim, shallow end)",
       ["swimming"], [], WEEKEND, ["afternoon"], ALL_YEAR, "low", False,
       {"afternoon": "12pm-1pm"}, None, True),
    _a("sawyer-birding", "Birding walk at Lake Sawyer", "Lake Sawyer Regional Park",
       ["birding", "photography"], ["early_mornings"], EVERY_DAY, ["morning"], ALL_YEAR, "free", True),
    _a("sawyer-dogs", "Dog walk around the park", "Lake Sawyer Regional Park",
       ["dog_walks"], [], EVERY_DAY, ["morning", "evening"], ALL_YEAR, "free", True),

    # history and town
    _a("museum", "Black Diamond Museum visit", "Black Diamond Historical Society & Museum, Railroad Ave (free)",
       ["history", "photography"], [], [3, 5, 6], ["morning", "afternoon"], ALL_YEAR, "free", False),
    _a("bakery", "Coffee and pastries at the Black Diamond Bakery", "Black Diamond Bakery",
       ["coffee", "baking"], [], EVERY_DAY, ["morning"], ALL_YEAR, "low", False),
    _a("cribbage", "Cribbage and coffee", "Black Diamond Bakery",
       ["cards", "coffee"], [], [0, 2, 4, 6], ["afternoon"], ALL_YEAR, "low", False),
    _a("book-club", "Book club", "the Black Diamond Library (KCLS)",
       ["book_club"], [], [1, 3], ["evening"], ALL_YEAR, "free", False),
    _a("potluck", "Potluck picnic", "Black Diamond Civic Park",
       ["picnics", "cooking"], [], WEEKEND, ["afternoon"], WARM, "low", True),
    _a("farmers-market", "Maple Valley Farmers Market and coffee", "Maple Valley Farmers Market (Saturdays 9-2)",
       ["farmers_market", "coffee", "cooking"], ["crowds"], [5], ["morning"], [5, 6, 7, 8, 9], "low", True,
       None, {"morning": "9am-2pm"}),

    # trails
    _a("franklin", "Franklin ghost town hike", "Franklin ghost town trail, Green River Gorge Rd",
       ["hiking", "history", "photography"], [], EVERY_DAY, ["morning", "afternoon"], ALL_YEAR, "free", True),
    _a("gorge", "Green River Gorge hike", "Green River Gorge Conservation Area",
       ["hiking", "photography", "fishing"], [], WEEKEND, ["morning", "afternoon"], ALL_YEAR, "free", True),
    _a("ten-trails-walk", "Evening walk on the Ten Trails paths", "Ten Trails trail network",
       ["dog_walks", "hiking", "running"], [], EVERY_DAY, ["evening"], ALL_YEAR, "free", True),
    _a("easy-run", "Easy 5K together", "Ten Trails trail network",
       ["running"], ["early_mornings"], [1, 3, 5], ["morning"], ALL_YEAR, "free", True),
    _a("rainier", "Mount Rainier day hike", "Mount Rainier National Park (about an hour's drive)",
       ["hiking", "photography"], ["long_drives", "early_mornings"], WEEKEND, ["morning"], [7, 8, 9], "low", True),

    # wheels and sport
    _a("mtb", "Mountain bike the Black Diamond Open Space", "Black Diamond Open Space singletrack",
       ["mountain_biking"], ["competitive"], EVERY_DAY, ["afternoon", "evening"], WARM, "free", True),
    _a("bmx", "BMX track session", "the BMX track by the Black Diamond Community Gym",
       ["bmx"], ["competitive"], EVERY_DAY, ["afternoon", "evening"], WARM, "free", True),
    _a("hoops", "Pickup basketball", "the court on Bruckners Way",
       ["basketball"], ["competitive"], EVERY_DAY, ["afternoon", "evening"], ALL_YEAR, "free", True),
    _a("little-league", "Catch a Little League game", "the ballfield by Black Diamond Elementary",
       ["baseball", "watch_sports"], [], [0, 2, 5], ["evening"], [4, 5, 6], "free", True,
       {"evening": "6pm-8pm"}),
    # doubles is four players on one court: a group of four fills it without a stranger
    _a("pickleball", "Pickleball doubles", "public courts in Maple Valley",
       ["pickleball"], ["competitive"], EVERY_DAY, ["morning", "evening"], ALL_YEAR, "free", True,
       None, None, False, False, TOGETHER, 4),
    _a("golf", "Nine holes at Lake Wilderness", "Lake Wilderness Golf Course, Maple Valley",
       ["golf"], ["spending_money"], EVERY_DAY, ["morning", "afternoon"], WARM, "mid", True),
    _a("rc-planes", "Fly RC planes at Flaming Geyser", "Flaming Geyser State Park model airfield",
       ["rc_planes"], [], WEEKEND, ["morning"], ALL_YEAR, "free", True),
    _a("tubing", "Tube the Green River", "Flaming Geyser State Park",
       ["tubing", "swimming"], ["crowds"], WEEKEND, ["afternoon"], [7, 8], "low", True),
    _a("geyser-hike", "Short hike and picnic at Flaming Geyser", "Flaming Geyser State Park",
       ["hiking", "picnics"], [], WEEKEND, ["afternoon"], ALL_YEAR, "free", True),
    _a("yoga", "Yoga on the lawn", "Lake Sawyer Regional Park lawn",
       ["yoga"], ["early_mornings"], WEEKEND, ["morning"], SUMMER, "free", True),

    # pubs, games and music
    _a("seahawks", "Watch the Seahawks over beers", "The Vault Taphouse & Beer Garden",
       ["watch_sports", "craft_beer"], ["crowds", "loud_places"], [0, 3, 6], ["afternoon", "evening"], [9, 10, 11, 12, 1], "low", False,
       # the usual kickoff slots, Pacific time; check the real schedule before telling a real person
       {"afternoon": "1:25pm-4:30pm", "evening": "5:20pm-8:30pm"}),
    _a("kraken", "Kraken hockey night", "Black Diamond Grill",
       ["watch_sports", "craft_beer", "dining"], ["loud_places"], [1, 3, 5], ["evening"], [10, 11, 12, 1, 2, 3, 4], "low", False,
       {"evening": "7pm-9:30pm"}),
    _a("vault-music", "Live music in the beer garden", "The Vault Taphouse & Beer Garden",
       ["live_music", "craft_beer"], ["loud_places", "late_nights"], [4, 5], ["evening"], ALL_YEAR, "low", False,
       {"evening": "7pm-10pm"}),
    _a("lumber-house", "Pints at Lumber House", "Lumber House brewery",
       ["craft_beer"], [], [3, 4, 5, 6], ["afternoon", "evening"], ALL_YEAR, "low", False),
    _a("big-block", "Brewpub dinner at Big Block", "Big Block Brewery, Black Diamond",
       ["craft_beer", "dining"], ["spending_money"], [3, 4, 5, 6], ["evening"], ALL_YEAR, "mid", False),
    # Team Trivia Wednesday at Farrelli's Maple Valley, 7-9pm, played in the bar, so 21+
    # (farrellispizza.com/event-location/maple-valley-farrellis, Dec 2026; Dec 4 Example #119)
    _a("trivia", "Trivia night as one team", "Farrelli's Pizza Maple Valley (in the bar)",
       ["trivia", "craft_beer"], ["loud_places", "competitive"], [2], ["evening"], ALL_YEAR, "low", False,
       {"evening": "7pm-9pm"}, min_age=21),
    _a("game-night", "Board game night", "a neighbor's table (the host rotates)",
       ["board_games", "cards"], [], [4, 5], ["evening"], ALL_YEAR, "free", False,
       None, None, False, True),

    # making and giving back
    _a("crafts", "Crafts and woodworking night", "a neighbor's garage workshop",
       ["crafts"], [], [2, 6], ["evening", "afternoon"], ALL_YEAR, "free", False,
       None, None, False, True),
    _a("garden-swap", "Garden workday and plant swap", "a Lawson Hills backyard (the host rotates)",
       ["gardening", "volunteering"], ["early_mornings"], WEEKEND, ["morning"], [3, 4, 5, 6, 7, 8, 9, 10], "free", True,
       None, None, False, True),
    _a("trail-cleanup", "Trail cleanup work party", "Green River Gorge Conservation Area",
       ["volunteering", "hiking"], ["early_mornings"], [5], ["morning"], ALL_YEAR, "free", True,
       {"morning": "9am-12pm"}),
]


def meets_together(activity):
    # True when the people in a group share one activity in one room. A help desk (one person at
    # a time) or an online class isn't a meetup, whatever its topic (Examples #91 and #98).
    return (activity.get("format") or TOGETHER) == TOGETHER


def team_size(activity):
    # the set team size of an activity played in teams (Example #99), or None
    team = activity.get("team")
    if isinstance(team, int) and not isinstance(team, bool) and team >= GROUP_MIN:
        return team
    return None


def group_max(activity):
    # the biggest group for this activity: one full team when it's played in teams that fit a
    # first meetup, one full court at rotating open play, otherwise GROUP_MAX
    team = team_size(activity)
    if team is not None and team <= GROUP_MAX:
        return team
    court = court_size(activity)
    if court is not None:
        return court
    return GROUP_MAX


def get(activity_id):
    i = 0
    while i < len(ACTIVITIES):
        if ACTIVITIES[i]["id"] == activity_id:
            return ACTIVITIES[i]
        i += 1
    return None


def age_limit(activity):
    # the venue's legal minimum age (21 at a bar), or None for all ages (Dec 4 Example #119)
    limit = activity.get("min_age")
    if limit is None:
        return None
    return int(limit)


ISO_DAY = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def sessions(activity):
    # the sessions of a class that builds week to week, as sorted (first night, last night) date
    # pairs, or [] when it isn't a series (Dec 7 Example #122). Unreadable pairs are skipped.
    out = []
    raw = activity.get("series") or []
    i = 0
    while i < len(raw):
        pair = raw[i]
        i += 1
        try:
            first_text, last_text = str(pair[0]), str(pair[1])
            if not (ISO_DAY.fullmatch(first_text) and ISO_DAY.fullmatch(last_text)):
                continue
            first = datetime.date.fromisoformat(first_text)
            last = datetime.date.fromisoformat(last_text)
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if last >= first:
            out.append((first, last))
    out.sort()
    return out


def court_size(activity):
    # players who can keep one court at rotating open play (Example #142), or None
    n = activity.get("rotate")
    if isinstance(n, int) and not isinstance(n, bool) and GROUP_MIN <= n <= GROUP_MAX:
        return n
    return None


def club(activity):
    # the private club whose members-only meetup this is, or None when it's open to the public
    # (Dec 9 Example #136). Blank or non-text values count as open.
    name = activity.get("club")
    if not isinstance(name, str) or not name.strip():
        return None
    return name.strip()
