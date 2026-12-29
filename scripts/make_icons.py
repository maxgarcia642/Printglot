"""Draws the program's icon: a sheet of listing paper that is also a speech bubble.

Only needed when the icon changes:  pip install cairocffi && python scripts/make_icons.py
"""
import math
import pathlib

import cairocffi as cairo

WEB = pathlib.Path(__file__).resolve().parent.parent / "src" / "printglot" / "web"
BLUE, WHITE, GREEN, LINE = (0x20 / 255, 0x40 / 255, 0x9A / 255), (1, 1, 1), (0.60, 0.84, 0.67), (0.13, 0.25, 0.60)


def rounded(c, x, y, w, h, r):
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    c.close_path()


def draw(size):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c = cairo.Context(s)
    c.scale(size / 100, size / 100)
    rounded(c, 0, 0, 100, 100, 20)
    c.set_source_rgb(*BLUE)
    c.fill()
    # the sheet, with a tail like a speech bubble
    c.move_to(20, 16)
    c.line_to(80, 16)
    c.line_to(80, 68)
    c.line_to(46, 68)
    c.line_to(29, 87)
    c.line_to(29, 68)
    c.line_to(20, 68)
    c.close_path()
    c.set_source_rgb(*WHITE)
    c.fill()
    for y in (22, 39, 56):
        c.rectangle(31, y, 38, 7)
        c.set_source_rgb(*GREEN)
        c.fill()
    if size >= 96:                       # too small to see in the smallest icon
        for y in (25.5, 34, 42.5, 51, 59.5):
            for x in (25.5, 74.5):
                c.arc(x, y, 1.9, 0, 2 * math.pi)
                c.set_source_rgb(*LINE)
                c.fill()
    return s


for n in (48, 128, 512):
    draw(n).write_to_png(str(WEB / ("icon-%d.png" % n)))
    print("icon-%d.png" % n)
