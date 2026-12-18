"""Inspect actual local ink against its pre-text plate, not character boxes or OCR."""
from PIL import Image, ImageColor, ImageDraw

from label_core import CheckError, choose_layout, font_face, paint, within


def linear(channel):
    s = channel / 255
    return s / 12.92 if s <= .04045 else ((s + .055) / 1.055)**2.4


LUT = tuple(map(linear, range(256)))


def luminance(rgb):
    return .2126 * LUT[rgb[0]] + .7152 * LUT[rgb[1]] + .0722 * LUT[rgb[2]]


def islands(mask):
    """8-connected regions on shaped line support. Do not split ligatures by guessing advances."""
    width, height = mask.size
    ink = bytearray(mask.tobytes())
    for seed in range(len(ink)):
        if ink[seed] < 32:
            continue
        todo = [seed]
        pixels = []
        while todo:
            n = todo.pop()
            if ink[n] < 32:
                continue
            y, x = divmod(n, width)
            pixels.append((x, y, ink[n]))
            ink[n] = 0
            for row in range(max(y - 1, 0), min(y + 2, height)):
                base = row * width
                for col in range(max(x - 1, 0), min(x + 2, width)):
                    if ink[base + col] >= 32:
                        todo.append(base + col)
        yield pixels


def problem(bg, final, z, *, alternate=False):
    """Return first problem with a half-open canvas ROI. None is not proof of readability."""
    left, top, right, bottom = z["box"]
    local = dict(z, x=z["x"] - left, base=z["base"] - top)
    plate = bg.crop(z["box"])
    actual = final.crop(z["box"]) if final is not None else paint(plate, [local])
    mask = Image.new("L", plate.size)
    face = font_face(z["font"], z["size"])
    ImageDraw.Draw(mask).text((local["x"], local["base"]), z["text"], font=face, fill=255, anchor="ls")
    tone = luminance(ImageColor.getrgb(z["color"]))
    before, after = plate.load(), actual.load()
    span = f"{z['lang']}[{z['start']}:{z['end']}]"
    seen = False
    for pixels in islands(mask):
        seen = True
        changed = False
        low, high, opaque = float("inf"), 0, True
        for x, y, _ in pixels:
            a, b = before[x, y], after[x, y]
            changed |= a != b
            opaque &= a[3] == 255
            luma = luminance(a)
            ratio = (max(luma, tone) + .05) / (min(luma, tone) + .05)
            low, high = min(ratio, low), max(ratio, high)
        code = None
        if not changed:
            code = "invisible_ink"
        elif opaque and high < 1.5:
            code = "faint_ink"
        elif alternate and (not opaque or low < 3):
            code = "unverified_alternative"
        if code:
            xs, ys, _ = zip(*pixels)
            roi = (left + min(xs), top + min(ys), left + max(xs) + 1, top + max(ys) + 1)
            return code, f"{span} local ink at {roi}; inspect sign, units and actual background"
    if not seen:
        return "unverified_ink", f"{span} no reliable stroke support in {z['box']}; inspect manually"
    return None


def shifted(z, dx, dy):
    a, b, c, d = z["box"]
    return dict(z, x=z["x"]+dx, base=z["base"]+dy, box=(a+dx, b+dy, c+dx, d+dy))


def plan(item, langs, bg):
    lines = choose_layout(item, langs)
    if not item["offsets"] or not any(problem(bg, None, z) for z in lines):
        return lines
    for dx, dy in item["offsets"]:
        trial = [shifted(z, dx, dy) for z in lines]
        if (all(within(z["box"], item["interiors"][z["lang"]]) for z in trial)
                and not any(problem(bg, None, z, alternate=True) for z in trial)):
            return trial
    return lines  # Let the final check reject the unsafe original, preserving diagnostics.


def placement_matches(item, langs, bg, records):
    expected = plan(item, langs, bg)
    keys = ("x", "base", "lang", "text", "size", "box")
    return len(expected) == len(records) and all(
        all(a[k] == b[k] for k in keys) for a, b in zip(expected, records))
