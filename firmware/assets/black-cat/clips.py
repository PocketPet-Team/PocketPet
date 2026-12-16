"""One-shot scores in milliseconds. A zero-length final beat holds until interrupted."""

from dataclasses import dataclass

from art import Pose as P


@dataclass(frozen=True)
class Clip:
    key: str
    title: str
    cue: str
    poster: int
    beats: tuple


CLIPS = (
    Clip(
        "content",
        "Slow blink",
        "CARE_CONTENT",
        0,
        (
            (210, P()),
            (100, P(eyes="half", angle=3)),
            (130, P(eyes="shut", head_y=1, angle=5)),
            (0, P()),
        ),
    ),
    Clip(
        "hungry",
        "Sniff for a snack",
        "CARE_HUNGRY",
        2,
        (
            (160, P(mouth="o", head_y=1, angle=-7)),
            (160, P(gaze=-1, head_x=-2, tilt=4, mouth="o", angle=-9)),
            (210, P(gaze=-1, head_x=-1, dx=2, tilt=7, fx=(("nose", 1, 16),), angle=-8)),
            (0, P(eyes="half", mouth="o", head_y=2, paws="hold", angle=-11)),
        ),
    ),
    Clip(
        "asleep",
        "Tuck nose under tail",
        "CARE_ASLEEP",
        3,
        (
            (160, P(eyes="half", head_y=2, ears="soft", angle=-6)),
            (180, P(eyes="shut", head_y=4, tilt=6, ears="soft", angle=-14)),
            (220, P(sleeping=0)),
            (0, P(sleeping=1, fx=(("z", 8, 12),))),
        ),
    ),
    Clip(
        "attentive",
        "Ears first",
        "CARE_ATTENTIVE",
        1,
        (
            (120, P(eyes="wide", ears="up", head_y=-2, angle=0)),
            (
                160,
                P(
                    eyes="wide",
                    ears="up",
                    head_y=-1,
                    tilt=-4,
                    angle=12,
                    fx=(("alert", 55, 3),),
                ),
            ),
            (0, P(eyes="wide", ears="up", head_y=-2, tilt=-3, angle=8)),
        ),
    ),
    Clip(
        "petted",
        "Cheek rub",
        "CARE_PETTED",
        2,
        (
            (140, P(eyes="smile", tilt=4, angle=4)),
            (160, P(eyes="smile", tilt=9, head_x=-1, angle=12, fx=(("heart", 2, 9),))),
            (200, P(eyes="shut", tilt=12, head_x=-2, angle=17, fx=(("heart", 3, 3),))),
            (0, P(eyes="smile", tilt=5, head_y=1, angle=7)),
        ),
    ),
    Clip(
        "eating",
        "Catch a fish",
        "CARE_EATING",
        1,
        (
            (140, P(gaze=-1, mouth="o", head_x=-1, paws="hold", fx=(("fish", 3, 30),))),
            (
                150,
                P(
                    gaze=-1,
                    mouth="o",
                    tilt=5,
                    dx=4,
                    paws="hold",
                    angle=4,
                    fx=(("fish", 4, 28),),
                ),
            ),
            (
                140,
                P(
                    eyes="shut",
                    mouth="chew",
                    head_y=2,
                    paws="hold",
                    angle=9,
                    fx=(("crumb", 14, 31),),
                ),
            ),
            (140, P(mouth="chew", head_x=1, paws="hold", angle=6)),
            (0, P(eyes="smile", mouth="chew", head_y=1, paws="hold")),
        ),
    ),
    Clip(
        "full",
        "Belly pats",
        "CARE_FULL",
        1,
        (
            (160, P(eyes="half", mouth="chew", head_y=1, paws="belly", angle=-4)),
            (
                170,
                P(
                    eyes="smile",
                    head_y=-2,
                    head_x=1,
                    paws="belly",
                    angle=-12,
                    fx=(("spark", 42, 13),),
                ),
            ),
            (0, P(eyes="shut", head_y=-1, paws="belly", angle=-9)),
        ),
    ),
    Clip(
        "exploring",
        "Follow a rustle",
        "CARE_EXPLORING",
        1,
        (
            (160, P(gaze=-1, paws="stalk", head_y=3, head_x=-3, tilt=6, angle=-5)),
            (
                160,
                P(
                    gaze=-1,
                    paws="stalk",
                    head_y=4,
                    head_x=-4,
                    tilt=10,
                    foot=1,
                    dx=1,
                    angle=0,
                ),
            ),
            (170, P(eyes="wide", ears="up", head_y=-1, angle=9)),
            (0, P(gaze=1, head_x=3, tilt=-7, dx=1, angle=12)),
        ),
    ),
    Clip(
        "playing",
        "Crouch and pounce",
        "CARE_PLAYING",
        2,
        (
            (120, P(eyes="smile", head_y=3, ears="soft", angle=-10)),
            (120, P(eyes="wide", head_y=-1, lift=2, dx=1, angle=7, paws="wave")),
            (
                170,
                P(
                    eyes="smile",
                    ears="soft",
                    mouth="o",
                    lift=6,
                    dx=2,
                    tilt=-5,
                    angle=16,
                    foot=1,
                    paws="wave",
                    fx=(("spark", 4, 17),),
                ),
            ),
            (150, P(eyes="shut", head_y=3, ears="soft", angle=-6, dx=2)),
            (0, P(eyes="smile", angle=8, paws="wave", dx=1)),
        ),
    ),
    Clip(
        "find",
        "Call from the pocket",
        "Accepted nearby Find",
        2,
        (
            (140, P(eyes="wide", ears="up", head_y=-2)),
            (140, P(mouth="o", head_x=1, head_y=-2, tilt=-6, fx=(("ping", 50, 9),))),
            (
                180,
                P(
                    eyes="shut",
                    mouth="o",
                    head_y=-2,
                    tilt=-8,
                    angle=10,
                    fx=(("ping", 54, 6),),
                ),
            ),
            (0, P(ears="up", tilt=-3, fx=(("echo", 51, 7),))),
        ),
    ),
    Clip(
        "low_power",
        "Fold the tail",
        "Asserted voltage warning",
        2,
        (
            (180, P(eyes="half", angle=-4, fx=(("battery", 44, 6),))),
            (
                190,
                P(
                    eyes="half",
                    ears="soft",
                    head_y=2,
                    angle=-14,
                    fx=(("battery", 44, 6),),
                ),
            ),
            (
                0,
                P(
                    eyes="half",
                    ears="soft",
                    head_y=3,
                    angle=-18,
                    paws="hold",
                    fx=(("battery", 44, 6),),
                ),
            ),
        ),
    ),
    Clip(
        "reunion",
        "Hello again",
        "Selected link restored",
        2,
        (
            (140, P(ears="up", gaze=1, tilt=-4)),
            (
                140,
                P(
                    eyes="smile",
                    paws="wave",
                    head_y=-1,
                    angle=11,
                    fx=(("note", 51, 6),),
                ),
            ),
            (
                180,
                P(
                    eyes="smile",
                    paws="wave",
                    head_y=-2,
                    angle=18,
                    fx=(("note", 54, 2),),
                ),
            ),
            (0, P(eyes="smile", paws="wave", angle=6)),
        ),
    ),
    Clip(
        "knead",
        "Make biscuits",
        "Petting variation",
        2,
        (
            (150, P(eyes="half", head_y=1, paws="knead", foot=1)),
            (140, P(eyes="shut", head_y=2, tilt=-3, paws="knead", foot=2, angle=3)),
            (150, P(eyes="smile", head_y=1, tilt=3, paws="knead", foot=-2, angle=5)),
            (140, P(eyes="shut", head_y=2, paws="knead", foot=2, angle=3)),
            (0, P(eyes="shut", paws="knead", angle=1)),
        ),
    ),
    Clip(
        "groom",
        "Wash one cheek",
        "Content variation",
        2,
        (
            (160, P(eyes="half", mouth="chew", paws="wash", foot=-2)),
            (160, P(eyes="shut", tilt=3, head_y=1, paws="wash", foot=1)),
            (210, P(eyes="shut", tilt=7, head_y=1, paws="wash", foot=4, angle=-4)),
            (0, P(eyes="half", tilt=3, paws="wash", foot=-2)),
        ),
    ),
    Clip(
        "stretch",
        "Wake-up stretch",
        "Wake variation",
        2,
        (
            (160, P(eyes="half", head_y=2, ears="soft", tilt=2)),
            (180, P(eyes="half", ears="soft", head_y=3, paws="stalk", angle=-8)),
            (
                220,
                P(
                    eyes="shut",
                    mouth="o",
                    ears="soft",
                    head_y=8,
                    head_x=-4,
                    dx=2,
                    paws="stretch",
                    angle=9,
                ),
            ),
            (0, P(eyes="half", ears="up", head_y=1)),
        ),
    ),
    Clip(
        "peek",
        "Hide in a box",
        "Play variation",
        1,
        (
            (150, P(eyes="half", ears="soft", head_y=8, paws="box", angle=-10)),
            (140, P(eyes="wide", gaze=1, head_y=3, paws="box", angle=-5)),
            (180, P(eyes="wide", ears="up", head_y=-1, paws="box", angle=8)),
            (0, P(gaze=-1, tilt=3, head_y=2, paws="box", angle=2)),
        ),
    ),
)
