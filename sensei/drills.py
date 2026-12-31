"""Deterministic Mind Training drill library.

Each drill is 3 to 5 minutes, phone-friendly, and led by Mitoshi.
Techniques are well-known general methods. Daily prompts are seeded
from the hunter and the calendar date so the same day always shows
the same items.
"""

import hashlib


# Stable rotation order. Index is chosen from user id + date.
DRILL_ORDER = (
    "memory_palace",
    "chunking",
    "active_recall",
    "names_faces",
    "number_pegs",
    "word_list",
    "focus_breath",
    "brain_health",
)

PALACE_ITEMS = (
    "lantern",
    "iron key",
    "red apple",
    "paper crane",
    "wooden drum",
    "glass marble",
    "silk scarf",
    "clay cup",
    "silver coin",
    "pine cone",
    "ink brush",
    "copper bell",
)

WORD_LIST = (
    "river",
    "candle",
    "bridge",
    "falcon",
    "garden",
    "mirror",
    "harbor",
    "compass",
    "thunder",
    "pillow",
    "orchard",
    "saddle",
    "lantern",
    "meadow",
    "anchor",
    "pebble",
    "violin",
    "canyon",
    "kettle",
    "sparrow",
)

FACE_NAMES = (
    "Amina",
    "Kenji",
    "Sofia",
    "Mateo",
    "Priya",
    "Lars",
    "Noor",
    "Elena",
)

FACE_TRAITS = (
    "a bright copper scarf",
    "round silver glasses",
    "a small star pin",
    "a deep green coat",
    "a carved wooden bead",
    "a white streak in dark hair",
    "a blue notebook under one arm",
    "a quiet half-smile",
)

NUMBER_PEGS = (
    (1, "bun"),
    (2, "shoe"),
    (3, "tree"),
    (4, "door"),
    (5, "hive"),
    (6, "sticks"),
    (7, "heaven"),
    (8, "gate"),
    (9, "vine"),
    (10, "hen"),
)

BRAIN_HEALTH_TIPS = (
    "Stand, look far away for 20 seconds, then drink a glass of water.",
    "Take a 5-minute walk after the next hour of sitting.",
    "Dim the screen and rest your eyes before the next quest.",
    "Eat a simple meal with water before more focus work.",
    "Step outside for daylight and three slow breaths.",
    "Put the phone in another room for the next work block.",
)


DRILLS = {
    "memory_palace": {
        "key": "memory_palace",
        "title": "Memory Palace",
        "duration_minutes": 4,
        "kind": "memory",
        "score_max": 5,
        "score_prompt": "Items recalled in order (0-5)",
        "mitoshi_line": (
            "Walk a route you know, hunter. Place each item in a doorway, "
            "then recall them in the same order."
        ),
        "self_check": "How many of the 5 items can you recall in order?",
    },
    "chunking": {
        "key": "chunking",
        "title": "Number Chunking",
        "duration_minutes": 4,
        "kind": "memory",
        "score_max": 12,
        "score_prompt": "Digits recalled in order (0-12)",
        "mitoshi_line": (
            "A long number is easier in short groups. Read the chunks, "
            "cover them, then write the full number."
        ),
        "self_check": "How many digits did you write correctly, in order?",
    },
    "active_recall": {
        "key": "active_recall",
        "title": "Active Recall",
        "duration_minutes": 3,
        "kind": "memory",
        "score_max": 3,
        "score_prompt": "Key points recalled (0-3)",
        "mitoshi_line": (
            "Close the page. Pull three key points from something you read "
            "today, without looking back."
        ),
        "self_check": "How many of the 3 key points did you recall cleanly?",
    },
    "names_faces": {
        "key": "names_faces",
        "title": "Names and Faces",
        "duration_minutes": 4,
        "kind": "memory",
        "score_max": 3,
        "score_prompt": "Names recalled (0-3)",
        "mitoshi_line": (
            "Link each name to a vivid picture. See the picture, then say "
            "the name."
        ),
        "self_check": "How many of the 3 names can you recall from the faces?",
    },
    "number_pegs": {
        "key": "number_pegs",
        "title": "Number Pegs",
        "duration_minutes": 5,
        "kind": "memory",
        "score_max": 10,
        "score_prompt": "Pegs recalled (0-10)",
        "mitoshi_line": (
            "Learn the rhyme pegs from 1 to 10. Each number hangs on its "
            "picture. Recite them without looking."
        ),
        "self_check": "How many of the 10 pegs can you recite in order?",
    },
    "word_list": {
        "key": "word_list",
        "title": "Word-List Recall",
        "duration_minutes": 5,
        "kind": "memory",
        "score_max": 8,
        "score_prompt": "Words recalled after 2 minutes (0-8)",
        "mitoshi_line": (
            "Study the list, put it away, wait 2 minutes, then write every "
            "word you still hold."
        ),
        "self_check": "After the 2-minute delay, how many of the 8 words remain?",
    },
    "focus_breath": {
        "key": "focus_breath",
        "title": "Breath Focus",
        "duration_minutes": 3,
        "kind": "focus",
        "score_max": 5,
        "score_prompt": "Focus hold (0-5)",
        "mitoshi_line": (
            "One task only. Sit for 3 minutes and count breaths. When the "
            "mind wanders, return without scolding it."
        ),
        "self_check": "Rate how well you stayed with the breath, from 0 to 5.",
    },
    "brain_health": {
        "key": "brain_health",
        "title": "Brain-Health Check-in",
        "duration_minutes": 3,
        "kind": "health",
        "score_max": 4,
        "score_prompt": "Habits covered (0-4)",
        "mitoshi_line": (
            "Check sleep, water, movement, and a screen break. Take one tip "
            "into the rest of the day. This is training, not medicine."
        ),
        "self_check": "How many of the 4 habits did you honestly cover?",
    },
}


def all_drills():
    """Return every drill in rotation order."""

    return [DRILLS[key] for key in DRILL_ORDER]


def get_drill(key):
    """Return one drill dict, or None when the key is unknown."""

    return DRILLS.get(key)


def seed_int(user, day, salt):
    """Stable integer seed from hunter, date, and a drill salt."""

    raw = f"{user.id}:{day.isoformat()}:{salt}".encode("utf-8")
    return int(hashlib.sha256(raw).hexdigest(), 16)


def _pick(pool, seed, count):
    """Pick `count` distinct items from pool using a deterministic seed."""

    chosen = []
    used = set()
    cursor = seed
    while len(chosen) < count:
        index = cursor % len(pool)
        cursor //= max(len(pool), 2)
        if cursor == 0:
            cursor = seed + len(chosen) + 1
        item = pool[index]
        if item in used:
            # Walk forward until a free slot appears.
            for offset in range(len(pool)):
                candidate = pool[(index + offset) % len(pool)]
                if candidate not in used:
                    item = candidate
                    break
        used.add(item)
        chosen.append(item)
    return chosen


def daily_session(drill, user, day):
    """Attach today's phone-friendly steps and prompts to a drill."""

    key = drill["key"]
    seed = seed_int(user, day, key)
    session = {
        "key": key,
        "title": drill["title"],
        "duration_minutes": drill["duration_minutes"],
        "kind": drill["kind"],
        "score_max": drill["score_max"],
        "score_prompt": drill["score_prompt"],
        "mitoshi_line": drill["mitoshi_line"],
        "self_check": drill["self_check"],
        "steps": [],
        "prompt_lines": [],
        "tip": "",
    }

    if key == "memory_palace":
        items = _pick(PALACE_ITEMS, seed, 5)
        session["prompt_lines"] = [f"{index}. {item}" for index, item in enumerate(items, start=1)]
        session["steps"] = [
            "Pick a familiar 5-stop route: door, table, window, shelf, bed.",
            "Place one item at each stop with a vivid picture.",
            "Walk the route in your mind and see each item.",
            "Cover the list. Recall the 5 items in order.",
        ]
    elif key == "chunking":
        digits = "".join(str((seed >> (index * 3)) % 10) for index in range(12))
        chunks = [digits[0:3], digits[3:6], digits[6:9], digits[9:12]]
        session["prompt_lines"] = ["  ".join(chunks)]
        session["steps"] = [
            "Read the number as four chunks of three digits.",
            "Say each chunk aloud once.",
            "Cover the number for 20 seconds.",
            "Write the full 12-digit number from memory.",
        ]
    elif key == "active_recall":
        session["steps"] = [
            "Choose one thing you read today: a page, notes, or a quest brief.",
            "Close it. Do not look back.",
            "Write 3 key points in your own words.",
            "Open the source and mark how many points you actually held.",
        ]
    elif key == "names_faces":
        names = _pick(FACE_NAMES, seed, 3)
        traits = _pick(FACE_TRAITS, seed // 7, 3)
        pairs = [f"{name} — {trait}" for name, trait in zip(names, traits)]
        session["prompt_lines"] = pairs
        session["steps"] = [
            "Read each name and face cue.",
            "Turn the cue into a vivid picture that sounds like the name.",
            "Cover the list.",
            "Look at each face cue and say the matching name.",
        ]
    elif key == "number_pegs":
        session["prompt_lines"] = [f"{number} = {peg}" for number, peg in NUMBER_PEGS]
        session["steps"] = [
            "Read the 10 rhyme pegs once.",
            "Picture each peg: 1 bun, 2 shoe, and so on.",
            "Cover the list.",
            "Recite pegs 1 through 10 in order.",
        ]
    elif key == "word_list":
        words = _pick(WORD_LIST, seed, 8)
        session["prompt_lines"] = words
        session["steps"] = [
            "Study the 8 words for 40 seconds.",
            "Hide the list.",
            "Wait 2 minutes. Do not rehearse on paper.",
            "Write every word you still remember.",
        ]
    elif key == "focus_breath":
        session["steps"] = [
            "Put the phone face down after you start.",
            "Sit still for 3 minutes. Do only this.",
            "Count each breath: inhale, exhale, one.",
            "If the mind wanders, return to the next breath.",
        ]
    elif key == "brain_health":
        tip = BRAIN_HEALTH_TIPS[seed % len(BRAIN_HEALTH_TIPS)]
        session["tip"] = tip
        session["steps"] = [
            "Write last night's sleep hours.",
            "Note how much water you have had so far.",
            "Note any movement today, even a short walk.",
            "Take a 60-second screen break, then keep today's tip.",
        ]
        session["prompt_lines"] = [f"Today's tip: {tip}"]
    else:
        session["steps"] = ["Follow Mitoshi's drill, then record your score."]

    return session
