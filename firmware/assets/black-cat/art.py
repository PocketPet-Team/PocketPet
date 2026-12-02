"""Pixel masters for Inky. Coordinates are on a 64 by 48 logical grid."""

from dataclasses import dataclass

from PIL import Image, ImageDraw

SIZE = (64, 48)
INK, PAPER, CLEAR = 0, 255, 128


def layer():
    return Image.new("L", SIZE, CLEAR)


def stamp(scene, piece, x=0, y=0):
    alpha = piece.point(lambda p: 0 if p == CLEAR else 255)
    scene.paste(piece, (x, y), alpha)


def outlined(draw, points):
    draw.polygon(points, fill=PAPER, outline=INK)


def tail(angle):
    piece = layer()
    d = ImageDraw.Draw(piece)
    # A continuous hooked tail with a round tip and a white pocket inside the curl.
    d.polygon(
        [
            (31, 37),
            (36, 37),
            (41, 35),
            (45, 32),
            (47, 28),
            (47, 23),
            (46, 19),
            (46, 15),
            (48, 12),
            (51, 11),
            (54, 12),
            (56, 15),
            (56, 18),
            (55, 20),
            (53, 20),
            (52, 19),
            (52, 16),
            (51, 15),
            (50, 16),
            (50, 19),
            (52, 24),
            (52, 29),
            (50, 34),
            (47, 37),
            (42, 40),
            (38, 41),
            (32, 41),
        ],
        fill=INK,
    )
    return piece.rotate(
        angle, Image.Resampling.NEAREST, center=(35, 37), fillcolor=CLEAR
    )


def body(posture, foot):
    piece = layer()
    d = ImageDraw.Draw(piece)
    if posture == "stretch":
        d.polygon(
            [
                (9, 39),
                (13, 37),
                (20, 35),
                (25, 32),
                (31, 25),
                (36, 23),
                (40, 24),
                (42, 27),
                (41, 33),
                (39, 37),
                (39, 42),
                (35, 42),
                (35, 36),
                (36, 32),
                (32, 34),
                (28, 38),
                (21, 40),
                (14, 41),
                (9, 42),
                (7, 42),
                (7, 40),
            ],
            fill=INK,
        )
        d.line([(35, 28), (33, 30), (33, 32)], fill=PAPER)
        d.line([(13, 39), (16, 39), (20, 38)], fill=PAPER)
        return piece
    if posture == "stalk":
        d.polygon(
            [
                (13, 30),
                (20, 26),
                (31, 26),
                (38, 27),
                (42, 30),
                (43, 35),
                (41, 38),
                (40, 42),
                (36, 42),
                (35, 40),
                (35, 37),
                (29, 37),
                (25, 36),
                (21, 37),
                (18, 42),
                (14, 42),
                (14, 40),
                (17, 36),
                (13, 35),
            ],
            fill=INK,
        )
        d.line([(35, 33), (33, 35), (34, 37)], fill=PAPER)
        d.line([(14, 41 + foot), (17, 41 + foot)], fill=INK, width=2)
        return piece
    if posture == "belly":
        d.polygon(
            [
                (21, 26),
                (31, 25),
                (36, 27),
                (39, 32),
                (40, 36),
                (40, 40),
                (37, 42),
                (34, 42),
                (32, 41),
                (20, 42),
                (15, 41),
                (13, 39),
                (13, 35),
                (16, 31),
            ],
            fill=INK,
        )
        d.arc((15, 30, 32, 40), 12, 110, fill=PAPER)
        d.line([(15, 33), (16, 35), (19, 36)], fill=PAPER)
        d.line([(31, 33), (30, 35), (28, 36)], fill=PAPER)
        return piece
    d.polygon(
        [
            (19, 24),
            (31, 23),
            (35, 26),
            (37, 31),
            (39, 34),
            (39, 39),
            (37, 42),
            (32, 42),
            (30, 41),
            (28, 42),
            (22, 42),
            (20, 41),
            (17, 42),
            (14, 42),
            (13, 40),
            (15, 37),
            (15, 32),
        ],
        fill=INK,
    )
    # A small white crescent under the chin and long negative-space leg seams.
    d.line([(20, 31), (23, 33), (26, 33)], fill=PAPER)
    if posture == "hold":
        d.line([(17, 33), (19, 35), (22, 35)], fill=PAPER)
        d.line([(29, 33), (28, 35), (26, 35)], fill=PAPER)
    else:
        d.line([(19, 35), (19, 39), (18, 41)], fill=PAPER)
        d.line([(27, 35), (27, 39), (28, 41)], fill=PAPER)
    d.line([(34, 35), (32, 36), (31, 39)], fill=PAPER)
    if posture == "wave":
        d.polygon(
            [
                (16, 32),
                (12, 32),
                (9, 29),
                (7, 29),
                (6, 31),
                (7, 34),
                (11, 37),
                (16, 37),
                (19, 34),
            ],
            fill=INK,
        )
        d.line([(8, 31), (9, 32)], fill=PAPER)
    if foot:
        d.line((15, 42 + foot, 18, 42 + foot), fill=INK)
    return piece


def head(eyes, gaze, mouth, ears):
    piece = layer()
    d = ImageDraw.Draw(piece)
    tip = 3 if ears == "soft" else -1 if ears == "up" else 0
    # Tall triangular ears, one outward-facing ear and three cheek tufts.
    d.polygon(
        [
            (10, 20),
            (9, 9 + tip),
            (8, 5 + tip),
            (10, 5 + tip),
            (18, 10),
            (21, 12),
            (25, 11),
            (30, 12),
            (33, 9),
            (39, 4 + tip),
            (40, 5 + tip),
            (39, 17),
            (41, 21),
            (42, 22),
            (40, 23),
            (43, 25),
            (40, 26),
            (41, 27),
            (36, 29),
            (32, 31),
            (28, 32),
            (21, 32),
            (16, 31),
            (13, 29),
            (8, 28),
            (10, 26),
            (6, 25),
            (10, 23),
            (7, 22),
        ],
        fill=INK,
    )
    d.polygon([(11, 9 + tip), (16, 12 + tip), (12, 13 + tip)], fill=PAPER)
    d.line([(35, 12 + tip), (38, 8 + tip), (37, 12 + tip)], fill=PAPER)
    for cx in (17, 31):
        if eyes == "smile":
            d.line(
                [(cx - 3, 22), (cx - 2, 20), (cx - 1, 19), (cx + 1, 19), (cx + 3, 21)],
                fill=PAPER,
                width=2,
            )
        elif eyes == "shut":
            d.line([(cx - 3, 20), (cx - 1, 22), (cx + 1, 22), (cx + 3, 20)], fill=PAPER)
        elif eyes == "half":
            d.polygon(
                [(cx - 3, 20), (cx + 3, 20), (cx + 2, 22), (cx, 23), (cx - 2, 22)],
                fill=PAPER,
            )
            d.line((cx + gaze, 20, cx + gaze, 21), fill=INK)
        else:
            top = 16 if eyes == "wide" else 18
            d.rounded_rectangle((cx - 3, top, cx + 3, 23), radius=2, fill=PAPER)
            pupil_x = cx + gaze
            d.rectangle((pupil_x, top + 1, pupil_x + 1, 22), fill=INK)
    d.line((23, 24, 25, 24), fill=PAPER)
    if mouth == "o":
        d.ellipse((23, 26, 26, 29), outline=PAPER)
    elif mouth == "chew":
        d.line([(21, 27), (23, 28), (25, 27), (27, 27), (29, 26)], fill=PAPER)
    else:
        d.line(
            [(21, 26), (22, 27), (23, 27), (24, 26), (25, 27), (26, 27), (27, 26)],
            fill=PAPER,
        )
    for points in [
        [(5, 21), (9, 22)],
        [(4, 27), (9, 26)],
        [(40, 22), (44, 20)],
        [(41, 26), (45, 27)],
    ]:
        d.line(points, fill=INK)
    d.line((10, 23, 13, 24), fill=PAPER)
    d.line((36, 24, 39, 23), fill=PAPER)
    return piece


def curl(stage):
    piece = layer()
    d = ImageDraw.Draw(piece)
    # Back, rump and head form a low loaf. The tail crosses both front paws.
    d.polygon(
        [
            (12, 35),
            (15, 30),
            (22, 27),
            (28, 24),
            (34, 21),
            (40, 20),
            (47, 21),
            (51, 24),
            (54, 28),
            (55, 33),
            (54, 38),
            (50, 41),
            (42, 43),
            (23, 43),
            (15, 40),
        ],
        fill=INK,
    )
    face = layer()
    f = ImageDraw.Draw(face)
    f.polygon(
        [
            (9, 32),
            (9, 21),
            (8, 17),
            (10, 17),
            (18, 23),
            (22, 23),
            (26, 21),
            (31, 17),
            (31, 26),
            (34, 29),
            (35, 34),
            (31, 37),
            (24, 39),
            (16, 38),
            (10, 36),
            (7, 34),
        ],
        fill=INK,
    )
    f.line([(11, 21), (14, 23), (11, 23)], fill=PAPER)
    f.line([(27, 23), (29, 21)], fill=PAPER)
    for cx in (15, 25):
        f.line([(cx - 2, 29), (cx, 31), (cx + 2, 31), (cx + 3, 30)], fill=PAPER)
    f.line((19, 33, 21, 33), fill=PAPER)
    f.line([(9, 32), (12, 33)], fill=PAPER)
    stamp(piece, face, 0, stage)
    d.line(
        [
            (52, 29),
            (52, 32),
            (50, 35),
            (47, 37),
            (42, 38),
            (32, 38),
            (28, 37),
            (24, 37),
            (22, 38),
            (22, 39),
        ],
        fill=PAPER,
    )
    d.line([(15, 39), (18, 40), (20, 40)], fill=PAPER)
    return piece


SYMBOLS = {
    "heart": (
        ".##...##.",
        "####.####",
        "#########",
        ".#######.",
        "..#####..",
        "...###...",
        "....#....",
    ),
    "spark": ("..#..", "..#..", "#####", "..#..", "..#.."),
    "z": ("####", "..#.", ".#..", "####"),
    "fish": ("...###..#", ".######.#", "##.######", ".######.#", "...###..#"),
    "note": ("..####", "..#..#", "..#..#", "###.##", "##..##"),
    "alert": ("##", "##", "##", "..", "##"),
    "crumb": ("##...", "....#"),
    "tick": ("....#", "...#.", "#.#..", ".#..."),
    "nose": ("..##.", "##..#", "....#"),
}


def effect(scene, name, x, y):
    d = ImageDraw.Draw(scene)
    if name in ("ping", "echo"):
        d.line([(x, y + 1), (x + 2, y + 3), (x + 2, y + 6)], fill=INK)
        if name == "ping":
            d.line([(x + 3, y - 2), (x + 6, y + 1), (x + 7, y + 6)], fill=INK)
    elif name == "battery":
        outlined(
            d,
            [
                (x, y),
                (x + 9, y),
                (x + 9, y + 2),
                (x + 11, y + 2),
                (x + 11, y + 4),
                (x + 9, y + 4),
                (x + 9, y + 6),
                (x, y + 6),
            ],
        )
        d.rectangle((x + 2, y + 2, x + 3, y + 4), fill=INK)
    else:
        for row, pixels in enumerate(SYMBOLS[name]):
            for col, pixel in enumerate(pixels):
                if pixel == "#":
                    d.point((x + col, y + row), fill=INK)


@dataclass(frozen=True)
class Pose:
    eyes: str = "open"
    gaze: int = 0
    mouth: str = "smile"
    ears: str = "rest"
    head_x: int = 0
    head_y: int = 0
    angle: int = 0
    tilt: int = 0
    lift: int = 0
    dx: int = 0
    foot: int = 0
    paws: str = "rest"
    sleeping: int | None = None
    fx: tuple = ()


def render(p):
    scene = Image.new("L", SIZE, PAPER)
    d = ImageDraw.Draw(scene)
    # Sparse ground marks stay put during the hop.
    d.line((16, 44, 24, 44), fill=INK)
    d.line((28, 44, 36, 44), fill=INK)
    if p.sleeping is not None:
        stamp(scene, curl(p.sleeping))
    else:
        stamp(scene, tail(p.angle), p.dx, -p.lift)
        stamp(scene, body(p.paws, p.foot), p.dx, -p.lift)
        face = head(p.eyes, p.gaze, p.mouth, p.ears)
        face = face.rotate(
            p.tilt, Image.Resampling.NEAREST, center=(25, 29), fillcolor=CLEAR
        )
        stamp(scene, face, p.dx + p.head_x, p.head_y - p.lift)
        if p.paws == "wash":
            x, y = 10 + p.foot, 24 - p.foot
            d.rounded_rectangle((x, y, x + 7, y + 11), radius=3, fill=INK)
            d.arc((x, y, x + 7, y + 8), 170, 355, fill=PAPER)
            d.line((x + 3, y + 2, x + 3, y + 4), fill=PAPER)
        elif p.paws == "knead":
            for x, step in [(17, p.foot), (25, -p.foot)]:
                y = 37 + step
                d.rounded_rectangle((x, y, x + 6, y + 5), radius=2, fill=INK)
                d.line(
                    [(x, y + 2), (x + 1, y + 4), (x + 4, y + 4), (x + 5, y + 3)],
                    fill=PAPER,
                )
        elif p.paws == "box":
            outlined(d, [(9, 32), (35, 34), (47, 29), (46, 41), (33, 45), (11, 42)])
            d.line([(33, 35), (33, 44)], fill=INK)
            outlined(d, [(9, 32), (15, 29), (37, 30), (34, 34)])
            outlined(d, [(34, 34), (47, 29), (51, 32), (38, 37)])
            d.line([(17, 36), (22, 37)], fill=INK)
    for name, x, y in p.fx:
        effect(scene, name, x, y)
    return scene.convert("1")
