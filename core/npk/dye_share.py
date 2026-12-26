"""
An outfit dye as a line of text to send to someone (HPDYE-...): the colours themselves, so nothing is uploaded. Only
letters and digits, as chat programs turn _ and * into formatting. The game's own codes are numbers for its server.
"""

from __future__ import annotations

import re
import zlib

from core.npk import outfit_dye

HEAD = "HPDYE-"
FORMAT = 1
DIGITS = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"  # base 58: none that look alike
LONGEST = 4000  # characters read of a code (a full one is about 200)
NOTCH = outfit_dye.GEAR_RANGE[1]  # wheel notches either way
GEARS = 2 * NOTCH + 1
OWN = 0xFF  # in place of a palette spot: the colour itself follows
PARTS = ("color", "hsv_pos_delta", "hsv_neg_delta")


class CodeError(ValueError):
    """kind: "empty", "bad", or "newer" (made by a later version of the app)."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


def _picked(colormap, pick) -> dict | None:
    """The colour of a spool and its wheel notches in this outfit's palette, as the tailor screen makes it."""
    group, index, *gears = pick
    if not (0 <= group < len(colormap.palette) and 0 <= index < len(colormap.palette[group])):
        return None
    base, steps = colormap.palette[group][index], colormap.gear_steps.get(group)
    if any(abs(g) > NOTCH for g in gears) or (any(gears) and not steps):
        return None
    colour = outfit_dye.with_gears(base, gears, steps) if steps else dict(base)
    return dict(colour, pick=list(pick))


def _same(a: dict, b: dict) -> bool:
    return all(str(a.get(p, "#000000")).lower() == str(b.get(p, "#000000")).lower() for p in PARTS)


def encode(outfit: str, version: str, colours: dict, colormap) -> str:
    """The code of a dye ({slot: colour}) for an outfit (its mesh's name) in a colour version."""
    name = outfit.encode("utf-8")
    data = bytearray([FORMAT, len(name)]) + name + bytearray([int(version), len(colours)])
    for number, colour in sorted(colours.items()):
        pick = colour.get("pick")
        made = _picked(colormap, pick) if pick else None
        if made is not None and _same(made, colour) and pick[0] < 15 and pick[1] < 16:
            turned = any(pick[2:5])
            data += bytes([number | (0x80 if turned else 0), pick[0] << 4 | pick[1]])
            if turned:
                h, s, v = (g + NOTCH for g in pick[2:5])
                data += ((h * GEARS + s) * GEARS + v).to_bytes(2, "big")
        else:
            data += bytes([number, OWN])
            data += b"".join(bytes.fromhex(str(colour.get(p) or "#000000").lstrip("#")) for p in PARTS)
    data += (zlib.crc32(bytes(data)) & 0xFFFF).to_bytes(2, "big")
    value, text = int.from_bytes(data, "big"), ""  # the first byte (FORMAT) is never 0: no digit is lost
    while value:
        value, digit = divmod(value, len(DIGITS))
        text = DIGITS[digit] + text
    return HEAD + text


def find(text: str) -> str | None:
    """The code in a copied text (a whole message, or one broken over lines), or None."""
    for tried in (text[:LONGEST], re.sub(r"\s+", "", text[:LONGEST])):
        for found in re.finditer(re.escape(HEAD) + f"([{DIGITS}]+)", tried, re.IGNORECASE):
            try:
                _open(found[1])
            except CodeError as error:
                if error.kind == "bad":
                    continue
            return HEAD + found[1]
    return None


def _open(digits: str) -> bytes:
    """A code's bytes, checked."""
    value = 0
    for digit in digits:
        at = DIGITS.find(digit)
        if at < 0:
            raise CodeError("bad")
        value = value * len(DIGITS) + at
    data = value.to_bytes((value.bit_length() + 7) // 8, "big")
    if len(data) < 6 or zlib.crc32(data[:-2]) & 0xFFFF != int.from_bytes(data[-2:], "big"):
        raise CodeError("bad")
    if data[0] != FORMAT:
        raise CodeError("newer" if data[0] > FORMAT else "bad")
    return data[:-2]


def decode(text: str) -> tuple[str, str, dict]:
    """(outfit, colour version, {slot: its spool (pick) or its colour}) of a code; CodeError when it isn't one."""
    if not text.strip():
        raise CodeError("empty")
    code = find(text)
    if code is None:
        raise CodeError("bad")
    data = _open(code[len(HEAD):])
    try:
        at = 2 + data[1]
        outfit, version, count = data[2:at].decode("utf-8"), str(data[at]), data[at + 1]
        at += 2
        found: dict = {}
        for _ in range(count):
            number, spot = data[at] & 0x7F, data[at + 1]
            turned, at = data[at] & 0x80, at + 2
            if spot == OWN:
                values = [data[at + i:at + i + 3] for i in (0, 3, 6)]
                if len(values[2]) != 3:
                    raise CodeError("bad")
                found[number] = {p: "#" + v.hex() for p, v in zip(PARTS, values)}
                at += 9
                continue
            gears = [0, 0, 0]
            if turned:
                packed = int.from_bytes(data[at:at + 2], "big")
                gears = [packed // GEARS ** i % GEARS - NOTCH for i in (2, 1, 0)]
                at += 2
            found[number] = {"pick": [spot >> 4, spot & 15, *gears]}
        if at != len(data):
            raise CodeError("bad")
    except (IndexError, UnicodeDecodeError) as error:
        raise CodeError("bad") from error
    return outfit, version, found


def colours_on(colormap, found: dict) -> dict:
    """decode's colours as a dye of this outfit; CodeError when they don't fit its parts or palette."""
    numbers = {slot.number for slot in colormap.slots}
    colours = {}
    for number, colour in found.items():
        made = _picked(colormap, colour["pick"]) if "pick" in colour else dict(colour)
        if number not in numbers or made is None:
            raise CodeError("bad")
        colours[number] = made
    return colours


__all__ = ["CodeError", "encode", "decode", "find", "colours_on", "HEAD"]
