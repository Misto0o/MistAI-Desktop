"""Which model reads a screenshot best? Speed, accuracy and tokens on four
made-up screens drawn here (nothing real is on them). REAL calls that cost a
little money; measures only, changes nothing in MistAI.

  A  Cohere describes, Gemini decides from the words (as the app does today)
  B  Cohere alone
  C  Gemini 3.8 Flash alone, called directly with YOUR key

    $env:GEMINI_API_KEY = "your key"
    python tools\\vision_compare.py C            # Gemini only: 8 calls
    python tools\\vision_compare.py A B C --reps 2
    python tools\\vision_compare.py C --pick     # numbered-list test: 30 calls

--pick: Gemini gets one window's picture and a numbered list of its controls
and answers with a number or none, never a position. Each of the 15 tasks is
asked twice: "list" (the list says where each item is) and "marks" (the
numbers are drawn on the picture instead).

The key is read from the environment only, sent only to Google in a header,
never printed or saved. Results: MistAI's data folder, logs/vision-<time>/.
"""
import argparse
import base64
import inspect
import io
import json
import os
import random
import re
import statistics
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import requests
from PIL import Image, ImageDraw, ImageFont

GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
GEMINI_PRICE = (0.75, 3.75)     # $ per 1M tokens in / out (third-party figures, Dec 2026)
W, H = 1920, 1080
BACK, PAPER, BAR, INK, SOFT = "#2b5d8a", "#f7f7f7", "#dfe6ee", "#111", "#333"

# title, rows, buttons, tick boxes, note, goal, right button, (value, answer), (tick, answer)
SCREENS = [
    ("Plant Watering Planner",
     [("Plant", "Boston Fern"), ("Next watering", "Thursday 14:35"), ("Water amount", "385 ml"),
      ("Room", "Kitchen window")],
     ["Skip once", "Water now", "Edit plan", "Close"],
     [("Send a reminder", True), ("Rain sensor", False)], "Tank level is low: 12% left",
     "The user wants to change the plan.", "Edit plan",
     ("water amount in ml", "385"), ("is 'Rain sensor' ticked", False)),
    ("Export Photos",
     [("Album", "Lake Trip"), ("Photos", "47 of 212 selected"), ("Format", "PNG"),
      ("Folder", "D:/Exports/lake-07")],
     ["Browse...", "Export", "Export all", "Cancel"],
     [("Keep location data", False), ("Resize to 2048 px", True)], "Estimated size: 318.6 MB",
     "The user wants to export only the selected photos.", "Export",
     ("estimated size in MB", "318.6"), ("is 'Keep location data' ticked", False)),
    ("Sync Status",
     [("Last sync", "09:41:07"), ("Files waiting", "1,806"), ("Speed", "7.3 MB/s"),
      ("Account", "Demo user 6")],
     ["Pause", "Retry failed", "Settings", "Quit"],
     [("Sync on battery", True), ("Limit upload speed", True)], "3 files failed: name too long",
     "The user wants the failed files to be tried again.", "Retry failed",
     ("number of files waiting (digits only)", "1806"), ("is 'Limit upload speed' ticked", True)),
    ("Timer Settings",
     [("Focus time", "52 min"), ("Break", "17 min"), ("Rounds", "4"), ("Sound", "Soft bell")],
     ["Reset", "Preview", "Apply", "Discard"],
     [("Start breaks by itself", False), ("Show in taskbar", True)], "You have unsaved changes",
     "The user wants to keep the changes.", "Apply",
     ("break length in minutes", "17"), ("is 'Start breaks by itself' ticked", False)),
]


# Title: one made-up window; returns the picture and each button's rectangle
def draw(screen):
    title, rows, buttons, ticks, note = screen[:5]
    big, small = (ImageFont.truetype("segoeui.ttf", n) for n in (20, 18))
    im = Image.new("RGB", (W, H), BACK)
    d = ImageDraw.Draw(im)
    x0, y0, x1, y1 = 360, 140, 1560, 900
    d.rectangle((x0, y0, x1, y1), fill=PAPER)
    d.rectangle((x0, y0, x1, y0 + 44), fill=BAR)
    d.text((x0 + 14, y0 + 8), title, font=big, fill=INK)
    for i, (name, value) in enumerate(rows):
        d.text((x0 + 40, y0 + 80 + i * 48), name, font=big, fill=SOFT)
        d.text((x0 + 420, y0 + 80 + i * 48), value, font=big, fill=INK)
    for i, (name, on) in enumerate(ticks):
        y = y0 + 400 + i * 46
        d.rectangle((x0 + 40, y, x0 + 62, y + 22), outline=SOFT, width=2)
        if on:
            d.line((x0 + 44, y + 11, x0 + 50, y + 18, x0 + 60, y + 4), fill="#0a7a2f", width=4)
        d.text((x0 + 76, y - 4), name, font=big, fill=INK)
    d.text((x0 + 40, y0 + 600), note, font=small, fill="#8a2020")
    where = {}
    for i, name in enumerate(buttons):
        x, y = x0 + 40 + i * 230, y1 - 90
        where[name] = (x, y, x + 200, y + 48)
        d.rounded_rectangle(where[name], 6, fill="#e6e6e6", outline="#777")
        d.text((x + 100 - d.textlength(name, font=big) / 2, y + 9), name, font=big, fill=INK)
    return im, where


def question(screen):
    goal, _button, value, tick = screen[5:]
    return (f"{goal} Reply with JSON only: {{\"button\": \"exact label of the one button to press\", "
            f"\"x\": centre x, \"y\": centre y, \"value\": \"{value[0]}\", \"ticked\": true or false "
            f"({tick[0]})}}. The picture is {W}x{H} pixels; x and y are in its pixels. "
            "Use null for anything you cannot tell.")


# Title: 1 or 0 for each thing asked
def score(answer, screen, where):
    _goal, button, value, tick = screen[5:]
    got = dict(button=0, value=0, ticked=0, click=0, click_1000=0)
    m = re.search(r"\{.*\}", answer or "", re.S)
    try:
        j = json.loads(m.group())
    except (AttributeError, ValueError):
        return got
    if not isinstance(j, dict):
        return got
    got["button"] = int(str(j.get("button", "")).strip().lower() == button.lower())
    got["value"] = int(re.sub(r"[^\d.]", "", str(j.get("value"))) == value[1])
    got["ticked"] = int(j.get("ticked") is tick[1])
    left, top, right, bottom = where[button]
    try:
        x, y = float(j["x"]), float(j["y"])
    except (KeyError, TypeError, ValueError):
        return got
    got["click"] = int(left <= x <= right and top <= y <= bottom)
    # Gemini often answers on a 0-1000 grid whatever it is asked for.
    got["click_1000"] = int(left <= x * W / 1000 <= right and top <= y * H / 1000 <= bottom)
    return got


def png(im):
    out = io.BytesIO()
    im.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


# Title: C -- the picture straight to Gemini with the user's own key
class Gemini:
    name = "C  Gemini 3.8 Flash alone"

    def __init__(self):
        self.key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not self.key:
            raise SystemExit('No key. First run:  $env:GEMINI_API_KEY = "your key"')
        self.tokens, self.timeout = [0, 0], 65

    def ask(self, im, prompt):
        r = requests.post(
            GEMINI_URL, headers={"x-goog-api-key": self.key}, timeout=self.timeout,
            json={"contents": [{"role": "user", "parts": [
                      {"inlineData": {"mimeType": "image/png", "data": png(im)}}, {"text": prompt}]}],
                  "generationConfig": {"maxOutputTokens": 2048,
                                       "thinkingConfig": {"thinkingLevel": "low"}}})
        if not r.ok:
            try:
                why = r.json()["error"]["message"]
            except Exception:
                why = ""
            raise RuntimeError(f"HTTP {r.status_code} {why}"[:200].replace(self.key, "<key>"))
        j = r.json()
        used = j.get("usageMetadata", {})
        self.tokens[0] += used.get("promptTokenCount", 0)
        self.tokens[1] += used.get("candidatesTokenCount", 0) + used.get("thoughtsTokenCount", 0)
        parts = (j.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))

    def cost(self):
        return sum(n * p for n, p in zip(self.tokens, GEMINI_PRICE)) / 1e6


# Title: B -- the picture to Cohere, as MistAI's own vision does
class Cohere:
    name = "B  Cohere alone"

    def __init__(self):
        import cohere
        from dotenv import load_dotenv

        load_dotenv(os.path.join(REPO, ".env"))
        from core.screen import CohereVision

        self.model, self.tokens = CohereVision.MODEL, [0, 0]
        self.client = cohere.ClientV2(os.environ["COHERE_API_KEY"])

    def ask(self, im, prompt):
        r = self.client.chat(model=self.model, max_tokens=600, messages=[{"role": "user", "content": [
            {"type": "image", "image": "data:image/png;base64," + png(im)},
            {"type": "text", "text": prompt}]}])
        used = r.usage.billed_units
        self.tokens[0] += int(used.input_tokens or 0)
        self.tokens[1] += int(used.output_tokens or 0)
        return r.message.content[0].text

    def cost(self):
        return None


# Title: A -- Cohere's description, then MistAI's agent model decides from it
class Today(Cohere):
    name = "A  Cohere describes, Gemini decides"

    def __init__(self):
        super().__init__()
        from core.config import APIKeyManager
        from core.screen import CohereVision

        self.keys = APIKeyManager()
        source = inspect.getsource(CohereVision.understand_screen)
        text = re.search(r'self\._call\(\s*((?:"[^"]*"\s*)+)', source).group(1)
        self.describe = "".join(json.loads(x) for x in re.findall(r'"[^"]*"', text))

    def ask(self, im, prompt):
        from core.config import with_owner

        words = super().ask(im, self.describe)
        prompt = f"SCREEN DESCRIPTION (from a vision model):\n{words}\n\n{prompt}"
        url = self.keys.get_api_url()
        r = requests.post(url, headers=with_owner(self.keys.get_headers(), url), timeout=65,
                          json={"mode": "agent", "model": "gemini", "message": prompt,
                                "system": "Reply with JSON only.",
                                "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json().get("response", "")


WAYS = {"A": Today, "B": Cohere, "C": Gemini}

# ============================================================
# NUMBERED-LIST TEST (--pick)
# ============================================================

WINDOW = (360, 140, 1560, 900)      # the made-up window inside draw()'s picture
PICK_TIMEOUT = 30                   # wait this long, to see how slow the slow ones are
PICK_LIMIT = 8                      # the limit planned for MistAI
STYLES = ("list", "marks")
# Unnamed toolbar icons on each screen (Windows' own icon font).
ICONS = {"printer": "\ue749", "bin": "\ue74d", "camera": "\ue722", "magnifier": "\ue721",
         "star": "\ue734", "speaker": "\ue767", "plus": "\ue710", "download": "\ue896"}
TOOLBARS = [("printer", "bin", "camera"), ("star", "magnifier", "bin"),
            ("speaker", "download", "star"), ("camera", "plus", "bin")]

# screen, task, kind, right item (None = "none"), item left out of the list
PICKS = [
    (1, "change the plan", "named", "Edit plan", None),
    (1, "print the plan", "icon", "printer", None),
    (1, "delete this plant", "icon", "bin", None),
    (1, "share the plan with a friend", "none", None, None),
    (2, "export only the selected photos", "named", "Export", None),
    (2, "choose a different folder", "named", "Browse...", None),
    (2, "search for a photo", "icon", "magnifier", None),
    (2, "cancel the export", "none", None, "Cancel"),
    (3, "try the failed files again", "named", "Retry failed", None),
    (3, "stop limiting the upload speed", "named", "Limit upload speed", None),
    (3, "change the sound volume", "icon", "speaker", None),
    (3, "pause the sync", "none", None, "Pause"),
    (4, "keep the changes", "named", "Apply", None),
    (4, "add another timer", "icon", "plus", None),
    (4, "print these settings", "none", None, None),
]


# Title: the window's picture and its items: (type, name or "", box, id)
def pick_window(screen, toolbar):
    im, where = draw(screen)
    d = ImageDraw.Draw(im)
    x0, y0, x1, _y1 = WINDOW
    big = ImageFont.truetype("segoeui.ttf", 20)
    glyphs = ImageFont.truetype("segmdl2.ttf", 24)
    items = [("button", name, box, name) for name, box in where.items()]
    for i, (name, _on) in enumerate(screen[3]):
        y = y0 + 400 + i * 46
        items.append(("checkbox", name, (x0 + 40, y - 4, int(x0 + 76 + d.textlength(name, font=big)),
                                         y + 26), name))
    for i, (name, value) in enumerate(screen[1]):
        y = y0 + 80 + i * 48
        for x, words in ((x0 + 40, name), (x0 + 420, value)):
            items.append(("text", words, (x, y, int(x + d.textlength(words, font=big)), y + 28),
                          f"text {words}"))
    for i, icon in enumerate(toolbar):
        box = (x1 - 220 + i * 66, y0 + 62, x1 - 176 + i * 66, y0 + 106)
        d.rounded_rectangle(box, 5, fill="#ececec", outline="#999")
        d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), ICONS[icon], font=glyphs,
               fill=INK, anchor="mm")
        items.append(("button", "", box, icon))
    items = [(t, n, (b[0] - x0, b[1] - y0, b[2] - x0, b[3] - y0), k) for t, n, b, k in items]
    return im.crop(WINDOW), items


# Title: one question -> (picture, prompt, {number: id}, right number or None)
def pick_question(case, seed, style):
    number, task, _kind, right, left_out = case
    im, items = pick_window(SCREENS[number - 1], TOOLBARS[number - 1])
    items = [it for it in items if it[3] != left_out]
    rng = random.Random(seed)       # the same order and numbers for both styles
    rng.shuffle(items)
    first = rng.randint(1, 40)
    w, h = im.size
    d, tag = ImageDraw.Draw(im), ImageFont.truetype("segoeuib.ttf", 14)
    lines, ids = [], {}
    for n, (kind, name, box, key) in enumerate(items, first):
        ids[n] = key
        line = f"[{n}] {kind} " + (f'"{name}"' if name else "(no name)")
        if style == "list":
            across, down = (box[0] + box[2]) * 500 // w, (box[1] + box[3]) * 500 // h
            line += f" at {across} across, {down} down"
        else:
            d.rectangle(box, outline="#d00000")
            wide = d.textlength(str(n), font=tag) + 6
            d.rectangle((box[0] - wide, box[1], box[0], box[1] + 18), fill="#d00000")
            d.text((box[0] - wide + 3, box[1] - 1), str(n), font=tag, fill="white")
        lines.append(line)
    how = ("Positions are the item's centre, from 0 to 1000 across and down the picture."
           if style == "list" else
           "Each item is outlined in red in the picture, with its number at its left.")
    prompt = (f"The picture is one window. Its items, numbered:\n" + "\n".join(lines) + f"\n\n{how}\n"
              f"The user wants to: {task}.\nWhich one item should be clicked? If no item in the list "
              'does that, answer none; never choose the nearest thing instead. Reply with JSON only: '
              '{"pick": number} or {"pick": "none"}.')
    return im, prompt, ids, next((n for n, key in ids.items() if key == right), None)


# Title: the number picked, "none", or "bad" (not a listed number)
def read_pick(answer, ids):
    m = re.search(r"\{.*\}", answer or "", re.S)
    try:
        got = json.loads(m.group())["pick"]
    except (AttributeError, KeyError, TypeError, ValueError):
        return "bad"
    if got is None or str(got).strip().lower() == "none":
        return "none"
    text = str(got).strip()
    return int(text) if text.isdecimal() and int(text) in ids else "bad"


def pick_result(pick, right):
    if pick == "bad":
        return "bad answer"
    if pick == "none":
        return "right" if right is None else "missed"
    return "right" if pick == right else "WRONG PICK"


def pick_summary(rows):
    n = len(rows)

    def count(what, some=rows):
        return sum(r["result"] == what for r in some)

    print(f"  right: {count('right')} of {n}")
    for kind, label in (("named", "named controls"), ("icon", "unnamed icons"),
                        ("none", "should say none")):
        some = [r for r in rows if r["kind"] == kind]
        print(f"    {label}: {count('right', some)} of {len(some)}")
    print(f"  WRONG PICK (would click the wrong thing): {count('WRONG PICK')}")
    print(f"  missed (said none, but it was there): {count('missed')}")
    print(f"  bad answers: {count('bad answer')}, failed calls: {count('failed')}")
    good = [r["seconds"] for r in rows if r["result"] != "failed"]
    if good:
        print(f"  time: typical {statistics.median(good):.1f} s, slowest answer {max(good):.1f} s")
    print(f"  answered within {PICK_LIMIT} s: {sum(s <= PICK_LIMIT for s in good)} of {n}")


def run_picks(way, out, reps):
    way.timeout = PICK_TIMEOUT
    rows = []
    for rep in range(reps):
        for i, case in enumerate(PICKS, 1):
            for style in STYLES:
                im, prompt, ids, right = pick_question(case, rep * 100 + i, style)
                im.save(os.path.join(out, f"pick-{rep + 1}-{i:02d}-{style}.png"))
                t0 = time.perf_counter()
                try:
                    answer, error = way.ask(im, prompt), ""
                except Exception as e:
                    answer, error = "", f"{type(e).__name__}: {e}"[:250]
                seconds = round(time.perf_counter() - t0, 2)
                pick = "" if error else read_pick(answer, ids)
                result = "failed" if error else pick_result(pick, right)
                rows.append(dict(style=style, rep=rep + 1, case=i, task=case[1], kind=case[2],
                                 result=result, pick=pick, picked=ids.get(pick, ""),
                                 right=right or "none", right_item=case[3] or "none",
                                 seconds=seconds, error=error, answer=answer[:400], prompt=prompt))
                # Saved after every call, so stopping early loses nothing.
                with open(os.path.join(out, "results.json"), "w", encoding="utf-8") as f:
                    json.dump(rows, f, indent=1)
                print(f"  {i:2d} {style:5s} {case[1]}: {result}, {seconds:.1f} s"
                      + (f" ({error})" if error else ""))
    for style in STYLES:
        print(f"\n{style}:")
        pick_summary([r for r in rows if r["style"] == style])
    print(f"\ntokens: {way.tokens[0]} in, {way.tokens[1]} out, about ${way.cost():.4f} in total")
    print(f"Saved in {out}")
    return 0 if all(r["result"] == "right" for r in rows) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare models on made-up screenshots (real calls).")
    ap.add_argument("ways", nargs="+", type=str.upper, choices=sorted(WAYS))
    ap.add_argument("--reps", type=int, help="tries per screen (default 2; 1 with --pick)")
    ap.add_argument("--pick", action="store_true", help="numbered-list test (C only, 30 calls)")
    args = ap.parse_args(argv)
    if args.pick and set(args.ways) != {"C"}:
        ap.error("--pick works with C only")
    if args.reps is None:
        args.reps = 1 if args.pick else 2
    if args.reps < 1:
        ap.error("--reps must be 1 or more")
    ways = [WAYS[w]() for w in dict.fromkeys(args.ways)]
    from core.config import memory_db_path

    out = os.path.join(os.path.dirname(memory_db_path()), "logs",
                       time.strftime("vision-%Y%m%d-%H%M%S"))
    os.makedirs(out)
    if args.pick:
        return run_picks(ways[0], out, args.reps)
    drawn = [draw(s) for s in SCREENS]
    for i, (im, _where) in enumerate(drawn, 1):
        im.save(os.path.join(out, f"screen-{i}.png"))
    results = []
    for way in ways:
        rows = []
        for rep in range(args.reps):
            for i, (screen, (im, where)) in enumerate(zip(SCREENS, drawn), 1):
                t0 = time.perf_counter()
                try:
                    answer, error = way.ask(im, question(screen)), ""
                except Exception as e:
                    answer, error = "", f"{type(e).__name__}: {e}"[:250]
                rows.append(dict(way=way.name, screen=i, rep=rep + 1, error=error, answer=answer[:400],
                                 seconds=round(time.perf_counter() - t0, 2),
                                 **score(answer, screen, where)))
                print(f"  {way.name[:1]} screen {i}: " + (f"FAILED {error}" if error
                                                          else f"{rows[-1]['seconds']:.1f} s"))
        results += rows
        good = [r["seconds"] for r in rows if not r["error"]]
        print(f"\n{way.name}: {len(good)} of {len(rows)} calls worked")
        if good:
            print(f"  time: typical {statistics.median(good):.1f} s, slowest {max(good):.1f} s")
            for key, label in (("button", "right button"), ("value", "right value"),
                               ("ticked", "right tick box"), ("click", "click position (pixels)"),
                               ("click_1000", "click position (if read as a 0-1000 grid)")):
                print(f"  {label}: {sum(r[key] for r in rows)} of {len(rows)}")
            cost = way.cost()
            print(f"  tokens: {way.tokens[0]} in, {way.tokens[1]} out"
                  + (f", about ${cost:.4f} in total" if cost is not None else ""))
        print()
    with open(os.path.join(out, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=1)
    print(f"Saved in {out}")
    return 0 if all(not r["error"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
