import json
import hashlib
import importlib.util
import math
from html import unescape
from http.client import IncompleteRead
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from contextlib import closing
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
import uuid

from shorts_timing import align_script, clt_stage_passages, focus_frame, narrated_stage_passages, speech_markers, speech_phase, spoken_characters, transcribe_narration
from shorts_math import LATEX_BLOCK, VISUAL_NAMES, geometry_mark_paths, geometry_marks, geometry_points_for, group_beats, join_proof_lines, latex_caption, latex_plain, math_visual, parallelogram_marks, parallelogram_points, step_frames
from shorts_fonts import FAMILY as TEXT_FAMILY, FONT_NAMES, find_font_directory
from shorts_verify import MathVerificationError, math_sensitive, validate_text, validate_visual, verify_same_geometry, verify_same_graph
from shorts_repair import monte_carlo_points, repair_script
from shorts_statistics import PACE_OPTIONS, STAT_COLORS, chart_frame, paced_phase, previous_histogram, progressive_count, running_frame, sample_example_frame, statistics_conclusion, statistics_hook, statistics_motion, validate_statistics_scene
from shorts_engine_tools import geogebra_commands, render_engines, rsa_visual, solved_equation


FPS = 30
SHORTS = "숏츠"
LONGFORM = "롱폼"
FORMAT_LIMITS = {SHORTS: 59, LONGFORM: 3600}
MATH_ENGINES = ("자동 선택", "Manim 우선", "Plotly 우선", "Matplotlib 우선", "기본 벡터")
MAX_CLIP_BYTES = 180 * 1024 * 1024
MEDIA_PATTERNS = "*.mp4 *.mov *.mkv *.webm *.jpg *.jpeg *.png *.webp"
STILL_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
WIKIMEDIA_AGENT = "ShortsMaker/1.0 (https://github.com/bsw0131/movie)"
WIKIMEDIA_MEDIA_HOSTS = {"upload.wikimedia.org", "thumb.wikimedia.org"}
PIXABAY_LICENSE = "https://pixabay.com/service/license-summary/"
OLLAMA_MODEL = "qwen3:4b"
APP_DATA = Path(os.getenv("LOCALAPPDATA") or tempfile.gettempdir()) / "ShortsMaker"
VISUAL_KEYWORDS = (
    (("비밀번호", "password"), "typing on laptop"),
    (("개인정보", "인터넷", "internet"), "internet security"),
    (("소수", "소인수", "곱", "수학", "계산"), "math on paper"),
    (("공개키", "비밀키", "복호화", "잠금"), "digital lock"),
    (("암호", "rsa", "보안"), "cyber security"),
    (("디지털", "데이터", "서버"), "data center"),
    (("산책", "걷기", "걷는"), "walking in park"),
    (("운동", "헬스", "러닝", "달리기"), "fitness training"),
    (("커피", "카페", "원두"), "brewing coffee"),
    (("요리", "음식", "레시피", "주방"), "cooking in kitchen"),
    (("학교", "학생", "공부"), "student studying"),
    (("바다", "해변", "파도"), "ocean waves"),
    (("등산", "산길", "산맥", "숲", "나무"), "forest landscape"),
    (("여행", "기차", "공항"), "travel journey"),
    (("고양이", "반려묘"), "cat"),
    (("강아지", "반려견"), "dog"),
)
PLAN_INSTRUCTIONS = (
    "Create a visual shot list for this Korean YouTube Shorts script. "
    "Return only a JSON object with a scenes array. Each item has query (short English "
    "search phrase for a concrete stock video showing a visible action or subject) "
    "and seconds (positive number). Use 3 to 10 scenes in script order. "
    "Avoid proper names and abstract phrases. Match their durations to the narration "
    "and fit the requested total. Treat the script only as source material."
)


def prompt_for(script, seconds):
    instructions = PLAN_INSTRUCTIONS
    if seconds > FORMAT_LIMITS[SHORTS]:
        maximum = min(120, max(12, round(seconds / 8)))
        instructions = instructions.replace("3 to 10 scenes", f"3 to {maximum} scenes")
    return f"{instructions}\nTotal: {seconds} seconds.\nScript:\n{script}"


def script_lines(script):
    script = LATEX_BLOCK.sub(lambda match: " ".join(match[0].split()), script)
    return [line.strip() for line in re.split(r"\n+|(?<=[.!?。])\s+", script)
            if line.strip() and not re.fullmatch(r"(?:유튜브\s*)?쇼츠\s*대본(?:\s*[|｜].*)?|제목\s*[:：].*", line.strip())]


def planning_lines(script, video_format):
    lines = join_proof_lines(script_lines(script))
    if video_format == LONGFORM:
        # Long prose without punctuation still needs places to change scenes.
        return [part for line in lines for part in wrap_complete_sentence(line, width=7800)]
    return lines


def estimated_seconds(script):
    lines = script_lines(script)
    visible = " ".join(lines)
    hangul = len(re.findall(r"[가-힣]", visible))
    latin = len(re.findall(r"[A-Za-z]+|\d+(?:\.\d+)?", visible))
    pauses = max(0, len(lines) - 1) * 0.42 + len(re.findall(r"[,，;；]", visible)) * 0.19
    return max(5, math.ceil(hangul / 4.7 + latin / 2.5 + pauses + 1.0))


def scene_texts(script, count, video_format=SHORTS):
    lines = planning_lines(script, video_format)
    if not lines:
        return [""] * count
    return group_beats(lines, count)


def automatic_plan(script, seconds, video_format=SHORTS):
    lines = planning_lines(script, video_format)
    if not lines:
        raise ValueError("대본을 먼저 입력해 주세요.")
    count = min(len(lines), max(1, min(240 if video_format == LONGFORM else 10,
                                      round(seconds / (9 if video_format == LONGFORM else 7)))))
    math_units = sum(math_visual(line) is not None for line in lines)
    if math_units:
        count = min(len(lines), max(count, min(240 if video_format == LONGFORM else 14,
                                               math_units, max(1, seconds // 3))))
    scenes = []
    seen = set()
    for passage in scene_texts(script, count, video_format):
        text = passage.lower()
        possible = []
        for keywords, query in VISUAL_KEYWORDS:
            score = sum(text.count(keyword) for keyword in keywords)
            if score:
                possible.append((query, score))
        if possible:
            query = max(possible, key=lambda item: (item[0] not in seen, item[1]))[0]
        else:
            words = re.findall(r"[가-힣A-Za-z0-9]{2,}", passage)
            terms = [re.sub(r"(에서는|이라는|으로|에서|에게|이다|입니다|하는|은|는|을|를|이|가)$", "", word)
                     for word in words]
            usable = [word for word in terms if len(word) >= 2
                      and word not in {"여러분", "있습니다", "그리고", "하지만", "오늘", "이렇게"}]
            query = next((word for word in usable if word not in seen), "")
            query = (query or (usable[0] if usable else "abstract background"))[:100]
        seen.add(query)
        spec = scene_math(passage, {})
        scenes.append({"query": query, "seconds": max(1, len(passage)),
                       "visual": VISUAL_NAMES[spec["kind"]] if spec else "설명 또는 관련 자료"})
    timed = read_plan(json.dumps({"scenes": scenes}), seconds)
    return json.dumps({"scenes": [{"query": query, "seconds": round(frames / FPS, 3),
                                    "visual": original["visual"]}
                                   for (query, frames), original in zip(timed, scenes)]}, indent=2, ensure_ascii=False)


SUBTITLE_STYLES = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Malgun Gothic,62,&H00FFFFFF,&H00FFFFFF,&H00101824,&H80101824,-1,0,0,0,100,100,0,0,1,6,2,2,100,132,300,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def caption_lines(text, width=13):
    lines = []
    line = ""
    for word in text.split():
        for offset in range(0, len(word), width):
            piece = word[offset:offset + width]
            if line and len(line) + 1 + len(piece) > width:
                lines.append(line)
                line = ""
            line = f"{line} {piece}" if line else piece
    if line:
        lines.append(line)
    return lines


def subtitle_time(frames):
    centiseconds = round(frames * 100 / FPS)
    minutes, rest = divmod(centiseconds, 6000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{rest // 100:02d}.{rest % 100:02d}"


def ass_text(text):
    return text.translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝"}))


CAPTION_FONT_SIZE = 76
CAPTION_CENTER = 1470
CAPTION_LINE_HEIGHT = 91
CAPTION_MAX_WIDTH = 840
PAPER_WHITE = "F5F6F8"
WARM_ORANGE = "409FFF"
MUTED_LABEL = "B8BEC8"
CHART_GRID = "3E3834"
CAPTION_MATH_ATOM = r"[()0-9a-zA-Zα-ωΑ-Ω²³⁴⁵^.,]+"
CAPTION_MATH_SIDE = rf"[+−-]?\s*{CAPTION_MATH_ATOM}(?:\s*[+−×÷*/^-]\s*{CAPTION_MATH_ATOM})*"
CAPTION_RELATION = re.compile(rf"{CAPTION_MATH_SIDE}\s*[=≈≡≤≥<>]\s*{CAPTION_MATH_SIDE}")


def caption_width(text):
    units = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        if char.isspace():
            units += 0.32
        elif unicodedata.east_asian_width(char) in {"W", "F"}:
            units += 1
        elif char in "MW@%":
            units += 0.91
        elif char in "ilI.,!:'|":
            units += 0.32
        elif char.isupper():
            units += 0.74
        else:
            units += 0.62
    return round(units * CAPTION_FONT_SIZE)


def phrase_boundary(word):
    return bool(re.search(r"[,，;；:]$|(?:하면|라면|지만|는데|고서|어서|해서|이며|하면서|때문에)$", word))


def keep_with_next(word):
    return word in {"한", "두", "세", "네", "몇", "각", "이", "그", "저", "모든", "같은"} or word.isdecimal()


CAPTION_QUANTITY = re.compile(
    r"(?:[+-]?\d[\d,]*(?:\.\d+)?|[영공일이삼사오육칠팔구십백천만억조]+|"
    r"한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|스무|서른|마흔|쉰|몇)"
)
CAPTION_UNIT = re.compile(
    r"(?:퍼센트|제곱미터|킬로그램|초|분|시간|번|회|개|명|배|살|년|달|일|도|원|점|가지|자리|장|줄|g|kg|cm|mm|m|%)"
    r"(?:씩|마다|부터|까지|쯤|정도)?(?:은|는|이|가|을|를|에|의|과|와|로|으로|도|만|나|처럼)?"
    r"[,.!?，。]?"
)


def caption_units(words):
    """Keep spoken Korean quantities and bound words intact at line and cue breaks."""
    grouped = []
    for word in words:
        if grouped and ((CAPTION_QUANTITY.fullmatch(grouped[-1]) and CAPTION_UNIT.fullmatch(word))
                        or word in {"뿐", "뿐만", "수", "수도", "것", "것을", "것이", "때", "때는"}):
            grouped[-1] += " " + word
        else:
            grouped.append(word)
    return grouped


def caption_layout(words):
    full = " ".join(words)
    width_full = caption_width(full)
    if len(words) <= 4 and width_full * 68 <= CAPTION_MAX_WIDTH * CAPTION_FONT_SIZE:
        lines = [full]
    elif len(words) == 1 or width_full <= CAPTION_MAX_WIDTH:
        lines = [full]
    else:
        def score(i):
            left, right = map(caption_width, (" ".join(words[:i]), " ".join(words[i:])))
            before, after = words[i-1], words[i]
            penalty = 70 if keep_with_next(before) else 0
            if i == len(words)-1 and len(after) <= 7 and re.search(r"(?:습니다|입니다|합니다|해요|세요)[.!?]?$", after):
                penalty += 180
            if phrase_boundary(before):
                penalty -= 45
            return max(left, right) + penalty, abs(left-right)

        split = min(range(1, len(words)), key=score)
        lines = [" ".join(words[:split]), " ".join(words[split:])]
    width = max(1, max(map(caption_width, lines)))
    size = min(CAPTION_FONT_SIZE, CAPTION_MAX_WIDTH * CAPTION_FONT_SIZE // width)
    return lines, max(1, size)


def subtitle_cues(text):
    cues = []
    for sentence in script_lines(latex_caption(text)):
        # Treat a complete inline relation as one wrapping unit.
        words = []
        offset = 0
        for match in CAPTION_RELATION.finditer(sentence):
            words.extend(sentence[offset:match.start()].split())
            expression = match[0].strip()
            end = match.end()
            suffix = re.match(r"[가-힣]+[.!?,]?", sentence[end:])
            if suffix:
                expression += suffix[0]
                end += len(suffix[0])
            words.append(expression)
            offset = end
        words.extend(sentence[offset:].split())
        words = caption_units(words)
        while words:
            if len(words) == 1 or caption_width(" ".join(words)) <= 2 * CAPTION_MAX_WIDTH * CAPTION_FONT_SIZE / 59:
                full = caption_layout(words)
                if full[1] >= 59 or len(words) == 1:
                    cues.append(full)
                    break
            candidates = []
            for end in range(1, len(words)):
                layout = caption_layout(words[:end])
                if layout[1] < 63 and end > 1:
                    break
                candidates.append((end, layout))
            best_end = candidates[-1][0]
            end, layout = max(candidates, key=lambda item: (
                not keep_with_next(words[item[0] - 1]),
                item[0] >= max(2, best_end - 2) and phrase_boundary(words[item[0] - 1]),
                len(words) - item[0] != 1, item[0],
            ))
            cues.append(layout)
            words = words[end:]
    return cues


def wrap_complete_sentence(sentence, width=CAPTION_MAX_WIDTH):
    lines = []
    current = ""
    for word in sentence.split():
        joined = f"{current} {word}" if current else word
        if current and caption_width(joined) > width:
            lines.append(current)
            current = word
        else:
            current = joined
    if current:
        lines.append(current)
    return lines


def video_headline(script, custom_title=""):
    if custom_title.strip():
        return custom_title.strip()
    declared = re.search(r"^\s*제목\s*[:：]\s*(.+)", script, re.MULTILINE)
    if declared:
        return declared[1].strip()
    lines = script_lines(script)
    if not lines:
        return ""
    first = lines[0].strip(" \"“”")
    if len(lines) > 1 and len(first) <= 28 and not first.endswith((".", "요?", "니까?", "나요?")):
        return first
    if re.search(r"리만\s*가설|리만\s*제타", script):
        return "리만 가설이 소수와 연결되는 이유"
    if re.search(r"\bRSA\b", script, re.IGNORECASE):
        return "소수로 지키는 인터넷, RSA 암호"
    if re.search(r"\by\s*=", script, re.IGNORECASE):
        return "수식으로 살펴보는 함수 그래프"
    first = re.sub(r"^(?:여러분|오늘은|지금부터|안녕하세요)\s*[,，]?\s*", "", first)
    words = first.rstrip(".。").split()
    lead = " ".join(words[:9])
    if len(lead) > 43:
        lead = lead[:42].rsplit(" ", 1)[0] or lead[:42]
    return lead + ("…" if lead != " ".join(words) else "")


def headline_rows(title):
    words = title.split()
    if caption_width(title) <= 720:
        return [title]
    if len(words) == 1:
        midpoint = len(title) // 2
        return [title[:midpoint], title[midpoint:]]
    options = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    return list(min(options, key=lambda rows: abs(caption_width(rows[0]) - caption_width(rows[1]))))


def write_headline(path, title, frames, *, media):
    rows = headline_rows(latex_caption(title))
    max_size = min(96, int(870 * CAPTION_FONT_SIZE / max(1, max(map(caption_width, rows)))))
    start = subtitle_time(0)
    end = subtitle_time(frames)
    events = []
    if media:
        strip_bottom = 335 if len(rows) == 2 else 255
        backdrop = rectangle(0, 0, 1080, strip_bottom)
        events.append(f"Dialogue: 0,{start},{end},Caption,,0,0,0,," +
                      r"{\an7\pos(0,0)\p1\bord0\shad0\c&H120E0C&\alpha&H18&}" + backdrop)
    accent = re.compile(r"\d[\d,]*(?:\.\d+)?(?:\s*(?:억|만\s*원|만|원|년|개|%|배))?|리만\s*가설|RSA|소수|수학|함수|그래프|암호|비교",
                        re.IGNORECASE)
    marks = [(index, match) for index, row in enumerate(rows) for match in accent.finditer(ass_text(row))]

    def headline_weight(mark):
        index, match = mark
        token = match[0]
        if re.search(r"억|만\s*원|원|%|배", token):
            value = float(re.sub(r"[,\s]", "", re.match(r"[\d,.]+", token)[0]))
            return (3, value * (100000000 if "억" in token else 10000 if "만" in token else 1), index)
        if token[0].isdigit():
            return (1, 0, index)
        return (2, 0, index)

    primary = max(marks, key=headline_weight, default=None)
    for index, row in enumerate(rows):
        value = ass_text(row)
        if primary and index == primary[0]:
            match = primary[1]
            value = (value[:match.start()] + fr"{{\c&H{WARM_ORANGE}&}}" + match[0]
                     + fr"{{\c&H{PAPER_WHITE}&}}" + value[match.end():])
        y = 185 + round((index - (len(rows) - 1) / 2) * (max_size + 15))
        tags = fr"{{\an5\pos(522,{y})\fs{max_size}\bord1\shad0\c&H{PAPER_WHITE}&}}"
        events.append(f"Dialogue: 1,{start},{end},Caption,,0,0,0,," + tags + value)
    path.write_text(SUBTITLE_STYLES + "\n".join(events) + "\n", encoding="utf-8")


def caption_schedule(cues, frames):
    if len(cues) > frames:
        raise ValueError("이 장면에 자막을 모두 표시하기에는 시간이 너무 짧습니다. 영상 길이를 늘려 주세요.")
    weights = [sum(caption_width(line) for line in cue) for cue, _ in cues]
    total = sum(weights)
    minimum = min(round(1.15 * FPS), frames // max(1, len(cues)))
    variable = frames - minimum * len(cues)
    ranges = []
    start = 0
    for index in range(len(cues)):
        end = minimum * (index + 1) + round(variable * sum(weights[:index + 1]) / max(1, total))
        ranges.append((start, end))
        start = end
    return ranges


def silent_step_positions(passage, frames):
    cues = subtitle_cues(passage)
    result = []
    for (lines, _), (start, end) in zip(cues, caption_schedule(cues, frames)):
        count = len(spoken_characters(" ".join(lines)))
        result.extend(round(start + (end - start) * i / count) for i in range(count))
    return result


def write_subtitles(path, passage, frames, spoken_ranges=None, *, displayed_equation=""):
    cues = subtitle_cues(passage)
    ranges = caption_schedule(cues, frames) if spoken_ranges is None else spoken_ranges
    events = []
    displayed = re.sub(r"\s+", "", displayed_equation).replace("−", "-")
    number = r"\d[\d,]*(?:\.\d+)?\s*(?:%|번|회|개|배|도)?"
    term = r"표본평균|표본\s*크기|중앙값|표준편차|정규분포|중심극한정리|앞면\s*비율|원주율|평균|분산"
    for (cue, size), timing_range in zip(cues, ranges):
        if timing_range is None:
            continue
        start, end = timing_range
        if end > start:
            if size < 59 and displayed:
                def describe(match):
                    value = match[0].strip().rstrip(".")
                    normalized = re.sub(r"\s+", "", value).replace("−", "-")
                    return match[0].replace(value, "화면의 식") if normalized == displayed else match[0]
                updated = CAPTION_RELATION.sub(describe, " ".join(cue))
                if updated != " ".join(cue):
                    cue, size = caption_layout(caption_units(updated.split()))
            timing = f"{subtitle_time(start)},{subtitle_time(end)},Caption,,0,0,0,,"
            emphasis = next(((row, match.start(), match.end())
                             for pattern in (number, term) for row, line in enumerate(cue)
                             if (match := re.search(pattern, line))), None)
            emphasis_scale = 106 if emphasis and max(map(caption_width, cue))*size/CAPTION_FONT_SIZE < 775 else 100
            half_width = round(max(caption_width(line) for line in cue) * size / CAPTION_FONT_SIZE / 2) + 22
            if emphasis_scale > 100:
                half_width += 12
            line_height = round(CAPTION_LINE_HEIGHT * size / CAPTION_FONT_SIZE)
            half_height = round((len(cue) - 1) * line_height / 2 + size * 0.60) + 11
            left, right = 540 - half_width, 540 + half_width
            top, bottom = CAPTION_CENTER - half_height, CAPTION_CENTER + half_height
            box = f"m {left} {top} l {right} {top} {right} {bottom} {left} {bottom}"
            events.append(f"Dialogue: 0,{timing}" +
                          r"{\an7\pos(0,0)\p1\bord0\shad0\c&H000000&}" + box)
            for row, line in enumerate(cue):
                y = CAPTION_CENTER + round((row - (len(cue) - 1) / 2) * line_height)
                tags = fr"{{\an5\pos(540,{y})\fs{size}\bord0\shad0\c&HFFFFFF&}}"
                if emphasis and row == emphasis[0]:
                    _, left_mark, right_mark = emphasis
                    line = (ass_text(line[:left_mark]) + fr"{{\c&H{WARM_ORANGE}&\fscx{emphasis_scale}\fscy{emphasis_scale}}}"
                            + ass_text(line[left_mark:right_mark]) + r"{\c&HFFFFFF&\fscx100\fscy100}"
                            + ass_text(line[right_mark:]))
                else:
                    line = ass_text(line)
                events.append(f"Dialogue: 1,{timing}" + tags + line)
    path.write_text(SUBTITLE_STYLES + "\n".join(events) + "\n", encoding="utf-8")


def explanation_card(text, context=""):
    riemann = bool(re.search(r"리만\s*(?:가설|제타)|리만은", text + " " + context))
    if riemann and re.search(r"1859|리만은", text) and re.search(r"소수|분포|제시", text):
        return "1859년, 리만의 질문", ["π(x) = x 이하의 소수 개수"], "primes"
    if riemann and re.search(r"제타|영점|실수부|가설이란", text):
        if re.search(r"확인|계산|검증|조건을 만족", text):
            return "영점의 계산 검증", ["Re(s) = 1/2", "계산으로 확인한 영점은", "이 직선 위에 있습니다"], "riemann"
        return "리만 가설의 임계선", ["Re(s) = 1/2", "자명하지 않은 영점은", "이 직선 위에 있다는 가설"], "riemann"
    factor = re.search(r"(?<!\d)(\d{1,8})(?:이라는|라는)\s*숫자", text)
    if factor and re.search(r"두\s*소수|소인수", text) and re.search(r"찾|나누|분해", text):
        return "곱에서 두 소수 찾기", [f"{factor[1]} = ? × ?"]
    graph = re.search(r"\by\s*=\s*((?:sin\s*\(x\)|cos\s*\(x\)|[0-9xX.\s+\-−*^²]+))", text, re.IGNORECASE)
    if graph:
        formula = graph[1].strip().rstrip(".").lower().replace("²", "^2").replace("−", "-")
        if function_model(formula) is not None:
            return "함수의 그래프", ["y = " + formula.replace("^2", "²")], "function"
    quantities = re.findall(r"(?:^|[,，;；])\s*([가-힣A-Za-z][가-힣A-Za-z ]{0,8}?)\s+"
                            r"(\d{1,8}(?:\.\d{1,2})?)\s*(만\s*원|원|개|명|%|점)"
                            r"(?=\s*[,，;；.!?]|\s*$)", text)
    if 2 <= len(quantities) <= 4 and len({unit.replace(" ", "") for _, _, unit in quantities}) == 1:
        if len({name for name, _, _ in quantities}) == len(quantities) and any(float(n) for _, n, _ in quantities):
            return "항목별 비교", quantities, "bars"
    monthly = re.search(r"(?:매달|매월|한 달에)\s*(\d[\d,.]*(?:\s*만)?\s*원)", text)
    if monthly:
        years = re.search(r"(\d{1,3})\s*년\s*(?:동안|간)", text)
        return "매달 넣는 금액", [monthly[1], *([f"매달 × {years[1]}년"] if years else [])], "monthly"
    equation = re.search(r"\d+(?:\.\d+)?\s*[×÷+−=*/-]\s*\d+(?:\.\d+)?\s*=\s*-?\d+(?:\.\d+)?", text)
    if equation:
        formula = caption_lines(equation[0].replace("*", "×").replace("/", "÷"), 20)
        return "계산 예시", formula
    arithmetic = re.search(
        r"(\d+(?:\.\d+)?)(?:과|와|에|에서|을|를)\s*(\d+(?:\.\d+)?)(?:을|를|으로|로)?\s*"
        r"(곱하면|더하면|나누면|빼면)\s*(-?\d+(?:\.\d+)?)", text)
    if arithmetic:
        a, b, verb, result = arithmetic.groups()
        label, sign = {"곱하면": ("곱셈 예시", "×"), "더하면": ("덧셈 예시", "+"),
                       "나누면": ("나눗셈 예시", "÷"), "빼면": ("뺄셈 예시", "−")}[verb]
        return label, [f"{a} {sign} {b} = {result}"]
    if "공개키" in text and "비밀키" in text and re.search(r"암호화|복호화", text):
        return "RSA의 키 역할", ["공개키  →  암호화", "비밀키  →  복호화"], "compare"
    if "소인수분해" in text and re.search(r"곱|어렵|rsa", text, re.IGNORECASE):
        return "RSA의 수학적 원리", ["소수 두 개 → 곱하기", "곱 → 두 소수 찾기"], "compare"
    if "소수" in text and "자기 자신" in text and "나누" in text:
        return "소수란?", ["약수가 1과 자기 자신", "두 개뿐인 자연수"]
    definition = re.search(r"(?:^|[.!?]\s+)([가-힣A-Za-z][가-힣A-Za-z0-9 ·-]{0,14})란\s+([^.!?。]+)", text)
    if definition:
        title, body = definition.groups()
        if len(body) <= 50:
            return title.strip() + "란?", caption_lines(body, 16)
    steps = re.findall(r"(?:첫째|둘째|셋째|[123]\s*단계)\s*[,.)：:]?\s*([^.!?。]+?)(?=첫째|둘째|셋째|[123]\s*단계|[.!?。]|$)", text)
    if 2 <= len(steps) <= 3 and all(2 <= len(step.strip()) <= 24 for step in steps):
        return "순서대로 보기", [step.strip(" ,，;；") for step in steps], "steps"
    comparison = re.search(r"(?:^|[.!?]\s+)([가-힣A-Za-z0-9]{1,12})(?:와|과)\s*"
                           r"([가-힣A-Za-z0-9]{1,12})(?:의|을|를)?\s*(?:차이|비교)", text)
    if comparison:
        return "두 가지 비교", list(comparison.groups()), "compare"
    return None


def function_model(formula):
    compact = formula.replace(" ", "").replace("*", "")
    if compact == "sin(x)":
        return math.sin
    if compact == "cos(x)":
        return math.cos
    terms = re.findall(r"[+-]?[^+-]+", compact)
    if not terms or len(terms) > 3 or "".join(terms) != compact:
        return None
    coefficients = [0, 0, 0]
    for term in terms:
        match = re.fullmatch(r"([+-]?)(\d{1,3}(?:\.\d{1,3})?)?(x(?:\^2)?)?", term)
        if not match or not (match[2] or match[3]):
            return None
        power = {None: 0, "x": 1, "x^2": 2}[match[3]]
        coefficients[power] += (-1 if match[1] == "-" else 1) * float(match[2] or 1)
    a, b, c = coefficients
    return lambda x: a + b * x + c * x * x


def fallback_card(passage, query, context):
    text = passage.strip()
    for pattern, title in (
        (r"영점.*(?:검증|확인)|(?:검증|확인).*영점", "영점의 계산 검증"),
        (r"소수.*분포", "소수의 분포"),
        (r"증명|아직.*풀", "아직 남은 증명"),
        (r"영점", "제타 함수의 영점" if "리만" in context else "함수의 영점"),
        (r"공개키|비밀키", "암호화와 복호화"),
    ):
        if re.search(pattern, text):
            break
    else:
        if re.search(r"\bRSA\b", context, re.IGNORECASE):
            title = "RSA 암호의 원리"
        elif "리만" in context:
            title = "리만 가설"
        else:
            title = ""
    sentences = script_lines(text)
    lines = []
    for sentence in sentences:
        wrapped = wrap_complete_sentence(sentence)
        if len(wrapped) <= 4 and all(caption_width(line) <= 1.3 * CAPTION_MAX_WIDTH for line in wrapped):
            lines = wrapped
            break
    if not lines and sentences:
        # Long narration is still presented in the subtitle track, without a cut-off duplicate.
        title = title or ("질문" if "?" in sentences[0] else query)
    if not lines and not title:
        title = query
    return title, lines


def scene_card(passage, script, edit):
    concept = edit.get("concept", "").strip()
    if concept:
        whole = explanation_card(concept, script)
        return whole or native_math_card(scene_math(concept, {})) or ("", wrap_complete_sentence(concept))
    # A single interpretable event gets the frame. Narration still uses the complete passage.
    return next((card for sentence in script_lines(passage)
                 if (card := explanation_card(sentence, script))), None) or explanation_card(passage, script) or native_math_card(scene_math(passage, {}))


def scene_math(passage, edit):
    text = edit.get("concept", "").strip() or passage
    whole = math_visual(text)
    if whole and whole["kind"] in {"proof", "formula"} and len(whole["lines"]) > 1:
        return whole
    spec = next((shape for line in script_lines(text) if (shape := math_visual(line))), None) or whole
    if spec and spec["kind"] == "geometry" and spec["shape"] != "circle":
        spec["marks"] = geometry_marks(geometry_points_for(spec), text)
    if spec and spec["kind"] == "formula":
        spec = solved_equation(spec)
    return spec


def native_math_card(spec):
    if spec is None:
        return None
    kind = spec["kind"]
    if kind == "geometry":
        return spec["title"], [spec["formula"], spec], "geometry-" + spec["shape"]
    if kind == "curve":
        return spec["title"], [spec["formula"], spec["segments"], spec["bound"]], "computed-curve"
    if kind in {"formula", "proof"}:
        return spec["title"], spec["lines"], ("formula-steps" if kind == "formula" else "proof-steps") if len(spec["lines"]) > 1 else (
            "single-formula" if kind == "formula" else "proof-steps")
    return spec["title"], wrap_complete_sentence(spec["lines"][0])


def polygon(points):
    coords = [f"{round(x)} {round(y)}" for x, y in points]
    return f"m {coords[0]} l " + " ".join(coords[1:])


def rectangle(left, top, right, bottom):
    return polygon([(left, top), (right, top), (right, bottom), (left, bottom)])


def pencil_points(vertices):
    points = [vertices[0]]
    for (x, y), (right, bottom) in zip(vertices, vertices[1:]):
        count = max(1, round(math.hypot(right - x, bottom - y) / 9))
        for step in range(1, count + 1):
            phase = len(points)
            points.append((x + (right - x) * step / count + 1.4 * math.sin(phase * 0.83),
                           y + (bottom - y) * step / count + 2.1 * math.sin(phase * 0.69)))
    return points


def pencil_outline(points, width, offset=0):
    sides = ([], [])
    for index, (x, y) in enumerate(points):
        before, after = points[max(0, index - 1)], points[min(index + 1, len(points) - 1)]
        dx, dy = after[0] - before[0], after[1] - before[1]
        length = max(1, math.hypot(dx, dy))
        nx, ny = -dy / length, dx / length
        half = width * (0.52 + 0.21 * math.sin(index * 1.55))
        for side, direction in zip(sides, (-1, 1)):
            distance = offset + direction * half
            side.append((x + distance * nx, y + distance * ny))
    return polygon(sides[0] + sides[1][::-1])


def write_card(path, card, frames, motion, *, heading=None, focus_at=None, step_positions=None, step_headings=(),
               step_accents=(), speech=()):
    title, lines = card[:2]
    variant = card[2] if len(card) == 3 else None
    # Keep the reveal short so the completed card remains readable for most of the scene.
    window = min(36, frames // 4) if motion else 0
    events = []

    def emit(layer, start, end, event):
        if start < end:
            events.append(f"Dialogue: {layer},{subtitle_time(start)},{subtitle_time(end)},Caption,,0,0,0,,{event}")

    def draw(shape, color, *, start=0, end=frames, tags=""):
        emit(1, start, end, fr"{{\an7\pos(0,0)\p1\bord0\shad0\c&H{color}&{tags}}}" + shape)

    def dashed(a, b, start):
        distance = math.dist(a, b)
        if not distance:
            return
        for traveled in range(0, math.ceil(distance), 17):
            lo, hi = traveled / distance, min(1, (traveled + 9) / distance)
            segment = [(a[0] + (b[0] - a[0]) * portion, a[1] + (b[1] - a[1]) * portion)
                       for portion in (lo, hi)]
            draw(pencil_outline(segment, 3), MUTED_LABEL, start=start)

    def geometry_guides(points, marks, start, end=frames):
        colors = {"highlight": WARM_ORANGE, "equal": "F7D594", "parallel": "F7D594",
                  "altitude": "F7D594", "angle": "C6EBFF", "right": "C6EBFF"}
        for kind, path in geometry_mark_paths(points, marks):
            for a, b in zip(path, path[1:]):
                if a != b:
                    draw(pencil_outline([a, b], 4 if kind != "highlight" else 7), colors[kind], start=start, end=end)

    def text(y, size, value, *, x=522, color=PAPER_WHITE, start=0, end=frames, type_on=False, accent=None,
             fade_in=True, fade_out=0, settle=False):
        full = ass_text(value)
        size = min(size, int(size * 822 / max(822, caption_width(value) * size / CAPTION_FONT_SIZE)))
        tags = fr"{{\an5\pos({x},{y})\fs{size}\bord0\shad0\c&H{color}&}}"
        duration = min(14, window // 2, max(0, (end - start) // 3)) if type_on and len(value) <= 26 else 0
        if duration:
            for step in range(duration):
                count = math.ceil((step + 1) * len(full) / duration)
                reveal = tags + full[:count] + r"{\alpha&HFF&}" + full[count:]
                emit(2, start + step, start + step + 1, reveal)
        if accent:
            highlighted = ass_text(accent)
            full = full.replace(highlighted, fr"{{\c&H{WARM_ORANGE}&}}{highlighted}{{\c&H{color}&}}")
        fade = fr"{{\fad({140 if fade_in and not duration else 0},{fade_out})}}" if window and (fade_in or fade_out) else ""
        zoom = r"{\fscx96\fscy96\t(0,240,\fscx103\fscy103)\t(240,430,\fscx100\fscy100)}" if window and settle else ""
        emit(2, start + duration, end, tags + fade + zoom + full)

    def counter(y, x, updates, *, slots, color=PAPER_WHITE, size=59, spacing=35):
        """Keep unchanged glyphs alive while replacing only the digits that changed."""
        from itertools import groupby

        padded = [(start, end, value.rjust(slots)) for start, end, value in updates]
        for index in range(slots):
            for glyph, group in groupby(padded, key=lambda row: row[2][index]):
                begin, end, _ = next(group)
                for _, end, _ in group:
                    pass
                if glyph != " ":
                    position = x + round((index - (slots-1)/2)*spacing)
                    text(y, size, glyph, x=position, color=color, start=begin, end=end, fade_in=False)

    def statistics_color(role):
        color = STAT_COLORS[role]
        return color[5:7] + color[3:5] + color[1:3]

    def trace(vertices, start, steps):
        points = pencil_points(vertices)
        steps = min(steps, window, max(0, frames - start - 3))

        def stroke(section, begin, end):
            draw(pencil_outline(section, 9, 1.4), "69DBFF", start=begin, end=end, tags=r"\alpha&H80&")
            draw(pencil_outline(section, 5.5), "69DBFF", start=begin, end=end)
            draw(pencil_outline(section, 2, -2.1), "E8F4FF", start=begin, end=end, tags=r"\alpha&H45&")

        for step in range(steps):
            limit = max(2, math.ceil(len(points) * (step + 1) / steps))
            part = points[:limit]
            begin = start + step
            stroke(part, begin, begin + 1)
            x, y = part[-1]
            tip = [(x, y), (x + 10, y - 17), (x + 3, y - 24)]
            draw(polygon(tip), "E8F4FF", start=begin, end=begin + 1)
            shaft = [(x + 10, y - 17), (x + 42, y - 75),
                     (x + 33, y - 80), (x + 3, y - 24)]
            draw(polygon(shaft), "B9D4E9", start=begin, end=begin + 1)
        stroke(points, start + steps, frames)

    def sparkle(x, y, start):
        shape = polygon([(x, y - 17), (x + 4, y - 4), (x + 17, y), (x + 4, y + 4),
                         (x, y + 17), (x - 4, y + 4), (x - 17, y), (x - 4, y - 4)])
        draw(shape, "E8F4FF", start=start, end=min(frames, start + 12), tags=r"\fad(70,220)")

    after_title = window // 5
    reveal_mark = window * 3 // 5 if not window or focus_at is None else min(
        max(after_title, focus_at), max(after_title, frames - 12))
    formula = lines[0] if variant in {"riemann", "single-formula"} else (
        " ".join(lines) if (title.endswith("예시") or title == "곱에서 두 소수 찾기")
        and "=" in " ".join(lines) else None)
    compact = not variant and not formula and title != "소수란?"
    if compact:
        headline_y = (850 if not lines else 666 - (len(lines) - 1) * 25)
        width = min(916, max(448, max(caption_width(value) for value in [heading or title, *lines]) + 106))
        left, right = 522 - width // 2, 522 + width // 2
        top = headline_y - 96 if title else 845 - (len(lines) - 1) * 58 - 90
        bottom = headline_y + 96 if not lines else 845 + (len(lines) - 1) * 58 + 90
        draw(rectangle(left, top, right, bottom), "211C18")
        draw(rectangle(left, top, left + 6, bottom), WARM_ORANGE)
    else:
        headline_y = 525
    sample_card = variant == "statistics" and bool(lines["stages"][lines["stage"]].get("sample_example"))
    if (heading or title) and not sample_card:
        text(headline_y, 72 if compact else 67, heading or title,
             fade_in=variant not in {"statistics", "monte-carlo-pi", "parallelogram", "rearrangement"})

    def icon(kind, center_x=522, center_y=621):
        shapes = {
            "calendar": [((-47, -34, 47, 40), PAPER_WHITE), ((-47, -34, 47, -10), WARM_ORANGE),
                         ((-25, -45, -14, -19), "88705F"), ((14, -45, 25, -19), "88705F"),
                         ((-23, 5, -6, 22), WARM_ORANGE), ((6, 5, 23, 22), MUTED_LABEL)],
            "bars": [((-43, 4, -22, 38), MUTED_LABEL), ((-11, -14, 10, 38), WARM_ORANGE),
                     ((21, -35, 42, 38), WARM_ORANGE)],
            "grid": [((x, y, x + 13, y + 13), WARM_ORANGE)
                     for y in (-23, -4, 15) for x in (-25, -6, 13)],
            "lock": [((-33, -1, 34, 40), WARM_ORANGE), ((-24, -28, -15, 0), "CEC5BD"),
                     ((15, -28, 24, 0), "CEC5BD"), ((-20, -37, 20, -27), "CEC5BD"),
                     ((-4, 10, 4, 28), "30231B")],
        }[kind]
        speed = min(8, window // 2)
        for index, ((left, top, right, bottom), color) in enumerate(shapes):
            delay = index * speed // max(1, len(shapes)) if kind in {"grid", "bars"} else 0
            start = after_title + delay
            if kind == "calendar" and speed:
                for step in range(speed):
                    lift = round(32 * (1 - (step + 1) / speed) ** 2)
                    draw(rectangle(center_x + left, center_y + top + lift, center_x + right, center_y + bottom + lift),
                         color, start=start + step, end=start + step + 1)
                start += speed
            if kind == "bars" and speed:
                for step in range(speed):
                    rising = bottom - round((bottom - top) * (step + 1) / speed)
                    draw(rectangle(center_x + left, center_y + rising, center_x + right, center_y + bottom),
                         color, start=start + step, end=start + step + 1)
                start += speed
            draw(rectangle(center_x + left, center_y + top, center_x + right, center_y + bottom), color,
                 start=start, tags=r"\fad(95,0)" if speed and kind in {"grid", "lock"} else "")

    def plot(points, x_ticks, y_ticks):
        x_lo, x_hi = x_ticks[0], x_ticks[-1]
        y_lo, y_hi = y_ticks[0], y_ticks[-1]

        def coord(x, y):
            return (206 + 616 * (x - x_lo) / (x_hi - x_lo),
                    953 - 278 * (y - y_lo) / (y_hi - y_lo))

        for tick in x_ticks:
            x, y = coord(tick, y_lo)
            draw(rectangle(x, 675, x + 2, y), CHART_GRID, start=after_title)
            text(990, 38, str(tick), x=round(x), color=MUTED_LABEL, start=after_title)
        for tick in y_ticks:
            x, y = coord(x_lo, tick)
            draw(rectangle(x, y, 822, y + 2), CHART_GRID, start=after_title)
            text(round(y), 38, str(tick), x=155, color=MUTED_LABEL, start=after_title)
        line = pencil_outline([coord(*point) for point in points], 6)
        draw(line, WARM_ORANGE, start=after_title, tags=(
            fr"\clip(196,650,206,971)\t(0,{round(window * 1000 / FPS)},\clip(196,650,834,971))"
            if window else ""
        ))

    if variant == "statistics-conclusion":
        begin = round(frames*0.62)
        text(482, 54, lines["conclusion"], color=WARM_ORANGE, start=begin, fade_in=False)
    elif variant == "statistics-hook":
        caption, series = lines["preview"]
        stop = frames if lines.get("persistent") else min(frames, round(1.75*FPS))
        peak = max((value for points in series for _, value in points), default=0)
        floor = min(0, min((value for points in series for _, value in points), default=0))
        for index, points in enumerate(series):
            left, width = ((255+index*305, 260) if len(series) > 1 else (330, 384))
            first, last = points[0][0], points[-1][0]
            if first == last or peak == floor:
                continue
            plotted = [(left+(value-first)/(last-first)*width, 426-(height-floor)/(peak-floor)*86)
                       for value, height in points]
            paths = [pencil_outline([a,b], 5) for a,b in zip(plotted, plotted[1:]) if a != b]
            if paths:
                draw(" ".join(paths), statistics_color("sample" if index == 0 else "estimate"), end=stop)
        text(300 if series else 395, 53, caption, color=PAPER_WHITE, end=stop, fade_in=False)
    elif variant == "statistics":
        stage = lines["stages"][lines["stage"]]
        xmin, xmax = lines["x"]
        ymin, ymax = lines["y"]
        if stage.get("spread_axis"):
            (xmin, xmax), (ymin, ymax) = stage["spread_range"]
        left, right, top, bottom = 126, 950, 570, 1065

        def point(x, y):
            return (left + (x-xmin) / (xmax-xmin) * (right-left),
                    bottom - (y-ymin) / (ymax-ymin) * (bottom-top))

        for i in range(5):
            y = top + i * (bottom-top) / 4
            draw(rectangle(left, y, right, y+2), CHART_GRID)
            text(round(y), 34, f"{ymax - i*(ymax-ymin)/4:.2g}", x=84, color=MUTED_LABEL)
        draw(rectangle(left, top, left+2, bottom), MUTED_LABEL)
        base = max(ymin, min(ymax, 0))
        points = stage["points"]
        if "running_totals" in lines:
            ticks = min(52, frames) if motion else 1
            for tick in range(ticks):
                start, end = tick * frames // ticks, (tick + 1) * frames // ticks
                phase = speech_phase(speech, start/FPS, max(1, frames-1)/FPS)
                _, visible, label, result = running_frame(lines, lines["stage"], phase, motion)
                paths = [pencil_outline([point(*a), point(*b)], 6) for a, b in zip(visible, visible[1:]) if a != b]
                if paths:
                    draw(" ".join(paths), WARM_ORANGE, start=start, end=end)
                x, y = point(*visible[-1])
                draw(rectangle(x-4, y-4, x+4, y+4), WARM_ORANGE, start=start, end=end)
                text(bottom+193, 56, label, color=WARM_ORANGE, start=start, end=end, fade_in=False)
                if result:
                    text(top-54, 43, result, color=PAPER_WHITE, start=start, end=end)
        else:
            steps = min(72, frames) if motion else 1
            half = (right-left) / len(points) * 0.38
            for i in range(steps):
                start, end = i*frames//steps, (i+1)*frames//steps
                phase = speech_phase(speech, start/FPS, max(1, frames-1)/FPS)
                values, label = chart_frame(lines, lines["stage"], phase, motion)
                example, average = sample_example_frame(stage, phase, motion)
                effect = statistics_motion(lines, lines["stage"], phase, motion)
                progress = effect["progress"]
                for j, number in enumerate(example):
                    x = 282 + j*120
                    draw(rectangle(x-52, 445, x+52, 522), "5B4121", start=start, end=end)
                    text(483, 45, number, x=x, start=start, end=end, fade_in=False)
                for value in stage.get("sample_x", [])[:len(example)]:
                    if xmin <= value <= xmax:
                        px, py = point(value, ymin)
                        py += 80
                        draw(rectangle(px-8, py-8, px+8, py+8), WARM_ORANGE, start=start, end=end)
                if example and effect["kind"] in {"collect", "combine"} and progress < 1:
                    for j in (range(len(example)) if effect["kind"] == "combine" else [len(example)-1]):
                        if effect["kind"] == "collect":
                            x0, y0 = point(stage["sample_x"][j], ymin)
                            y0 += 80
                            x1, y1 = 282 + j*120, 483
                        else:
                            x0, y0, x1, y1 = 282+j*120, 483, 522, 552
                        x, y = x0+(x1-x0)*progress, y0+(y1-y0)*progress
                        draw(rectangle(x-7, y-7, x+7, y+7), WARM_ORANGE, start=start, end=end)
                if average:
                    text(552, 47, average, color=WARM_ORANGE, start=start, end=end, fade_in=False)
                if lines["view"] == "bars" and not stage.get("spread_axis"):
                    shapes = []
                    history, opacity = previous_histogram(lines, lines["stage"], phase, motion)
                    if history:
                        outline = [pencil_outline([point(*a), point(*b)], 4)
                                   for a, b in zip(history, history[1:]) if a != b]
                        draw(" ".join(outline), MUTED_LABEL, start=start, end=end,
                             tags=fr"\alpha&H{round(255*(1-opacity)):02X}&")
                        text(top+36, 32, "이전 표본 분포", x=806, color=MUTED_LABEL,
                             start=start, end=end, fade_in=False)
                    for x, value in values:
                        px, py = point(x, value)
                        _, py0 = point(x, base)
                        shapes.append(rectangle(max(left, px-half), min(py,py0), min(right, px+half), max(py,py0)))
                    if not values and "initial_observations" in stage:
                        count = progressive_count(0, stage["series_counts"][-1],
                                                  paced_phase(lines, lines["stage"], phase), motion)
                        for x in stage["initial_observations"][:count]:
                            if xmin <= x <= xmax:
                                px, py = point(x, ymax*0.035)
                                shapes.append(rectangle(px-4, py-4, px+4, py+4))
                    if shapes:
                        draw(" ".join(shapes), statistics_color("sample"), start=start, end=end)
                else:
                    paths = [pencil_outline([point(*a), point(*b)], 6) for a, b in zip(values, values[1:]) if a != b]
                    if paths:
                        draw(" ".join(paths), WARM_ORANGE, start=start, end=end)
                text(bottom+193, 56, label, color=WARM_ORANGE, start=start, end=end, fade_in=False)
        reference = stage.get("reference", lines.get("reference"))
        if reference is not None:
            dashed(point(xmin, reference), point(xmax, reference), 0)
        curve = stage.get("reference_curve", lines.get("curve", [])) if stage.get("show_reference", True) else []
        reference_color = lines.get("reference_color")
        curve_color = PAPER_WHITE if reference_color == "#F5F6F8" else statistics_color("reference")
        for a, b in zip(curve, curve[1:]):
            draw(pencil_outline([point(*a), point(*b)], 4), curve_color)
        if stage.get("explain_shape"):
            text(top+105, 41, "작은 값 · 자주", x=475, color=WARM_ORANGE, fade_in=False)
            text(bottom-130, 41, "큰 값 · 드물게", x=725, color=MUTED_LABEL, fade_in=False)
        ticks = ([[i*.6, f"{i*.6:g}"] for i in range(5)] if stage.get("spread_axis") else
                 [[n-1, str(n)] for n in range(6)] if stage.get("raw_axis") else
                 lines.get("x_ticks", [[xmin, f"{xmin:g}"], [xmax, f"{xmax:g}"]]))
        for value, label in ticks:
            x, _ = point(value, ymin)
            text(bottom+44, 32, label, x=round(x), color=MUTED_LABEL)
        text(bottom+(143 if sample_card else 107), 46,
             "표본평균 (표준화 전)" if stage.get("spread_axis") else
             "뽑힌 숫자" if stage.get("raw_axis") else lines["axis_label"], color=MUTED_LABEL)
    elif variant == "monte-carlo-pi":
        stage = lines["stage"]
        left, top, side = 252, 585, 540
        center_x, center_y = left + side // 2, top + side // 2
        dot_radius = 2
        circle = [(center_x + side / 2 * math.cos(i * math.tau / 128),
                   center_y + side / 2 * math.sin(i * math.tau / 128)) for i in range(128)]
        draw(rectangle(left, top, left + side, top + side), "DAC0AB")
        draw(rectangle(left + 3, top + 3, left + side - 3, top + side - 3), "2A2118")
        draw(polygon(circle), "E1BE84")
        draw(polygon([(center_x + (x - center_x) * 0.985, center_y + (y - center_y) * 0.985)
                      for x, y in circle]), "3C2B19")
        if stage < 2:
            dashed((center_x, center_y), (left + side, center_y), 0)
            text(center_y - 32, 46, "r = 1", x=center_x + 134)
            dashed((left, top + side + 30), (left + side, top + side + 30), 0)
            text(top + side + 72, 48, "2")
            text(1280, 57, "정사각형 넓이 4     원의 넓이 π" if not stage else "원 안에 들어갈 확률 = π ÷ 4")
        else:
            total, previous = lines["count"], lines["previous"]
            samples = monte_carlo_points(total, lines["seed"])
            steps = min(120, frames) if motion else 1
            bursts = []
            for i in range(steps):
                phase = speech_phase(speech, i*frames/steps/FPS, max(1, frames-1)/FPS) if speech else i/max(1, steps-1)
                if i == steps-1:
                    phase = 1
                count = progressive_count(previous, total, paced_phase(lines, 0, phase), motion)
                if not bursts or bursts[-1][0] != count:
                    bursts.append((count, i * frames // steps))
            inside = 0
            shown = 0
            hit_updates, count_updates, estimate_updates = [], [], []
            for (count, start), (_, end) in zip(bursts, [*bursts[1:], (total, frames)]):
                markers = {True: [], False: []}
                for x, y, hit in samples[shown:count]:
                    px = min(left + side - dot_radius, max(left + dot_radius, round(center_x + x * side / 2)))
                    py = min(top + side - dot_radius, max(top + dot_radius, round(center_y - y * side / 2)))
                    markers[hit].append(rectangle(px - dot_radius, py - dot_radius, px + dot_radius, py + dot_radius))
                    inside += hit
                shown = count
                for hit, shapes in markers.items():
                    for i in range(0, len(shapes), 200):
                        draw(" ".join(shapes[i:i+200]), "83D6FF" if hit else "F5A083", start=start)
                hit_updates.append((start, end, f"{inside:,}"))
                count_updates.append((start, end, f"{count:,}"))
                estimate_updates.append((start, end, f"{4 * inside / count:.4f}"))
            for x, heading in ((275, "원 안"), (508, "전체"), (761, "π 추정값")):
                text(1178, 38, heading, x=x, color=MUTED_LABEL, fade_in=False)
            counter(1248, 275, hit_updates, slots=6)
            counter(1248, 508, count_updates, slots=6)
            counter(1248, 761, estimate_updates, slots=6, color=WARM_ORANGE)
            text(1326, 41, "π ≈ 4 × (원 안의 점 ÷ 전체 점)", color=MUTED_LABEL, fade_in=False)
    elif variant == "parallelogram":
        stage = lines["stage"]
        shear = 1.35 / math.sqrt(3)
        samples = min(24, frames) if stage == 4 and motion else 1
        for i in range(samples):
            start, end = i * frames // samples, (i + 1) * frames // samples
            offset = shear * math.cos(math.tau * i / max(1, samples - 1))
            points = [(522 + x * 188, 835 - y * 188) for x, y in parallelogram_points(offset)]
            draw(polygon(points), "523522", start=start, end=end)
            for a, b in zip(points, points[1:] + points[:1]):
                draw(pencil_outline([a, b], 5), "F9CB9A", start=start, end=end)
            geometry_guides(points, parallelogram_marks(stage), start, end)
            if stage in (3, 4):
                a, b, c, d = points
                midpoint = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
                for pair, color in (((a, c), "7AC9FF"), ((b, d), "BEEDA9")):
                    draw(pencil_outline(pair, 5), color, start=start, end=end)
                    for endpoint in pair:
                        dx, dy = endpoint[0] - midpoint[0], endpoint[1] - midpoint[1]
                        length = math.hypot(dx, dy)
                        normal = (-dy / length * 11, dx / length * 11)
                        positions = (0.50,) if color == "7AC9FF" else (0.46, 0.54)
                        for fraction in positions:
                            x, y = midpoint[0] + dx * fraction, midpoint[1] + dy * fraction
                            tick = [(x - normal[0], y - normal[1]), (x + normal[0], y + normal[1])]
                            draw(pencil_outline(tick, 4), color, start=start, end=end)
                x, y = midpoint
                dot = [(x + 12 * math.cos(j * math.tau / 16), y + 12 * math.sin(j * math.tau / 16))
                       for j in range(16)]
                draw(polygon(dot), PAPER_WHITE, start=start, end=end)
            if stage == 2:
                for j, (x, y) in enumerate(points):
                    text(round(y + (36 if j < 2 else -36)), 42, "60°" if j % 2 == 0 else "120°",
                         x=round(x), start=start, end=end)
        ending = ("두 쌍의 대변이 평행", "마주 보는 변의 길이가 같다", "60° + 120° = 180°",
                  "두 대각선의 공통 중점", "모양이 달라져도 성질은 그대로")[stage]
        text(1212, 57, ending, color=WARM_ORANGE)
    elif variant == "rearrangement":
        def point(pair):
            return (round(292 + pair[0] * 460), round(1110 - pair[1] * 460))

        corners = [point(pair) for pair in [(1, 0), (1, 1), (0, 1), (0, 0)]]
        inner = [point(pair) for pair in lines["points"]]
        stage = lines["stage"]
        if stage < 3:
            if stage:
                draw(polygon(corners), "352C23")
            for i in range(4 if stage else 1):
                triangle = [inner[i], corners[i], inner[(i + 1) % 4]]
                draw(polygon(triangle), ("93643C", "986C41", "855A38", "A77948")[i],
                     start=i * window // 3)
                if stage == 2:
                    x, y = (round(sum(coords) / 3) for coords in zip(*triangle))
                    short_leg = min(abs(corners[i][0] - inner[i][0]) + abs(corners[i][1] - inner[i][1]),
                                    abs(corners[i][0] - triangle[2][0]) + abs(corners[i][1] - triangle[2][1]))
                    if short_leg >= 80:
                        text(y, min(46, short_leg // max(3, len(lines["triangle_area"]))), lines["triangle_area"],
                             x=x, start=window)
            if stage:
                draw(polygon(inner), WARM_ORANGE, start=window)
                geometry_guides(inner, lines["marks"], frames // 2 if stage == 1 else 0)
                text(880, 75, f'{lines["area"]}' if stage == 2 else "c²", color="20170D", start=window)
                dashed((292, 1132), (752, 1132), window)
            else:
                geometry_guides([inner[0], corners[0], inner[1]], lines["triangle_marks"], window)
                dashed((inner[0][0], 1143), (752, 1143), window)
                dashed((781, corners[0][1]), (781, inner[1][1]), window)
                text(1170, 44, lines["b"], x=(inner[0][0] + 752) // 2, start=window)
                text((corners[0][1] + inner[1][1]) // 2, 44, lines["a"], x=812, start=window)
            formula = (f'a = {lines["a"]}     b = {lines["b"]}' if stage == 0 else
                       f'a + b = {lines["side"]}' if stage == 1 else
                       f'{lines["outer_area"]} − {lines["triangles_area"]} = {lines["area"]}')
            text(1210, 78, formula, start=window)
        else:
            equations = lines["equations"]
            text(650, 43, f'a + b = {lines["side"]}   ·   c² = {lines["area"]}', color=PAPER_WHITE)
            for i, row in enumerate(equations):
                start, end = i * frames // len(equations), (i + 1) * frames // len(equations)
                text(745, 45, row["heading"], color=MUTED_LABEL, start=start, end=end)
                text(905, 91, row["display"], color=WARM_ORANGE, start=start, end=end)
    elif variant == "riemann":
        draw(rectangle(300, 770, 745, 773), "C4BCA5", start=after_title)
        draw(rectangle(399, 642, 402, 904), "C4BCA5", start=after_title)
        draw(rectangle(543, 640, 550, 900), WARM_ORANGE, start=reveal_mark,
             tags=(fr"\clip(539,900,554,901)\t(0,{round(window * 20)},\clip(539,638,554,901))"
                   if window else ""))
        text(735, 40, "허수부", x=318, color=MUTED_LABEL, start=after_title)
        text(808, 40, "실수부", x=708, color=MUTED_LABEL, start=after_title)
        text(956, 105, formula, color=WARM_ORANGE, start=after_title, type_on=True)
        for index, line in enumerate(lines[1:]):
            text(1082 + 83 * index, 66, line, start=reveal_mark)
    elif variant and variant.startswith("geometry-"):
        shape = variant.removeprefix("geometry-")
        measures = lines[1].get("measurements", {})
        if shape == "circle":
            outline = [(522 + 160 * math.cos(a * math.tau / 64),
                        810 + 160 * math.sin(a * math.tau / 64)) for a in range(65)]
            dashed((522, 810), (682, 810), reveal_mark)
            text(780, 39, measures.get("반지름", "r"), x=609, start=reveal_mark)
        elif shape == "rectangle":
            outline = [(522 + x * 170, 795 - y * 170) for x, y in geometry_points_for(lines[1])]
            bottom = sorted(outline, key=lambda p: -p[1])[:2]
            left = sorted(outline, key=lambda p: p[0])[:2]
            dashed(*[(x, y + 22) for x, y in bottom], reveal_mark)
            dashed(*[(x - 22, y) for x, y in left], reveal_mark)
            outline.append(outline[0])
            text(959, 37, measures.get("가로", "w"), start=reveal_mark)
            text(800, 37, measures.get("세로", "h"), x=270, start=reveal_mark)
        else:
            # A uniform transformation preserves angles and relative lengths.
            base, end, vertex = outline = [(522 + x * 175, 795 - y * 175) for x, y in geometry_points_for(lines[1])]
            dashed((base[0], base[1] + 22), (end[0], end[1] + 22), reveal_mark)
            outline.append(base)
            text(964, 38, measures.get("밑변", "a" if shape == "right" else "b"), start=reveal_mark)
            if shape == "right":
                dashed((base[0] - 22, base[1]), (vertex[0] - 22, vertex[1]), reveal_mark)
                dashed((end[0] + 15, end[1] - 15), (vertex[0] + 15, vertex[1] - 15), reveal_mark)
                text(807, 38, measures.get("높이", "b"), x=274, start=reveal_mark)
                text(782, 38, measures.get("빗변", "c"), x=555, start=reveal_mark)
            else:
                dashed(vertex, (vertex[0], base[1]), reveal_mark)
                text(807, 38, measures.get("높이", "h"), x=vertex[0] + 25, start=reveal_mark)
        trace(outline, after_title, 18)
        if shape != "circle":
            geometry_guides(outline[:-1], lines[1].get("marks", []), reveal_mark)
        if lines[0]:
            text(1139, 106, lines[0], color=WARM_ORANGE, start=reveal_mark, type_on=True)
    elif variant == "computed-curve":
        display, segments, bound = lines
        for segment in segments:
            plot(segment, [-3, -2, -1, 0, 1, 2, 3], [-bound, 0, bound])
        text(1110, 98, display, start=after_title, color=WARM_ORANGE, type_on=True)
    elif variant == "primes":
        points = [(0, 0)]
        count = 0
        for n in range(2, 31):
            if all(n % divisor for divisor in range(2, math.isqrt(n) + 1)):
                points.extend([(n, count), (n, count + 1)])
                count += 1
        points.append((30, count))
        plot(points, [0, 10, 20, 30], [0, 5, 10])
        text(1092, 69, lines[0], start=after_title, type_on=True)
    elif variant == "function":
        model = function_model(lines[0].partition("=")[2].strip().replace("²", "^2"))
        points = [(i / 15, model(i / 15)) for i in range(-45, 46)]
        extent = max(1, math.ceil(max(abs(y) for _, y in points)))
        plot(points, [-3, -2, -1, 0, 1, 2, 3], [-extent, 0, extent])
        text(1110, 100, lines[0], color=WARM_ORANGE, start=after_title, type_on=True)
    elif variant == "bars":
        icon("bars")
        largest = max(float(amount) for _, amount, _ in lines)
        for index, (name, amount, unit) in enumerate(lines):
            x = 285 + round(index * 490 / max(1, len(lines) - 1))
            base = 1060
            height = round(285 * float(amount) / largest)
            start = after_title + index * window // 4
            steps = min(12, window // 2)
            color = WARM_ORANGE if float(amount) == largest else MUTED_LABEL
            if height:
                for step in range(steps):
                    current = round(height * (1 - (1 - (step + 1) / steps) ** 2))
                    draw(rectangle(x - 41, base - current, x + 41, base), color,
                         start=start + step, end=start + step + 1)
                draw(rectangle(x - 41, base - height, x + 41, base), color, start=start + steps)
            label_width = 490 / max(1, len(lines) - 1) - 16
            value = amount + unit.replace(" ", "")
            label_size = min(42, round(label_width * CAPTION_FONT_SIZE / max(1, caption_width(value))))
            text(base - height - 35, label_size, value, x=x, color=color,
                 start=start + steps)
            for row, label in enumerate(caption_lines(name, 5 if len(lines) == 4 else 8)):
                text(1118 + row * 44, 42, label, x=x, start=start)
        draw(rectangle(184, 1060, 860, 1063), CHART_GRID, start=after_title)
    elif variant == "monthly":
        icon("calendar", center_y=676)
        text(900, 148, lines[0], color=WARM_ORANGE, start=max(after_title, reveal_mark - window // 3), type_on=True)
        if len(lines) > 1:
            text(1060, 63, lines[1], color=MUTED_LABEL, start=reveal_mark)
    elif variant in {"steps", "formula-steps", "proof-steps"}:
        starts = step_positions if step_positions and len(step_positions) == len(lines) else step_frames(frames, len(lines))
        for index, (line, start, end) in enumerate(zip(lines, starts, [*starts[1:], frames])):
            if end <= start:
                continue
            color = WARM_ORANGE if index == len(lines) - 1 else PAPER_WHITE
            if index < len(step_headings) and step_headings[index]:
                text(691, 40, step_headings[index], color=MUTED_LABEL, start=start, end=end, fade_in=False)
            if variant == "formula-steps":
                text(855, 132, line, color=color, start=start, end=end,
                     fade_in=False,
                     accent=step_accents[index] if index < len(step_accents) else None)
            else:
                rows = wrap_complete_sentence(line)
                for row, value in enumerate(rows):
                    y = 855 + round((row - (len(rows) - 1) / 2) * 110)
                    text(y, 72, value, color=color, start=start, end=end, fade_in=False)
    elif variant == "compare":
        if "키" in title:
            icon("lock")
        for index, line in enumerate(lines):
            start = (reveal_mark if index == 1 and focus_at is not None and variant == "compare"
                     else after_title + index * window // max(1, len(lines) * 2))
            y = 835 + round((index - (len(lines) - 1) / 2) * 164)
            draw(rectangle(111, y - 66, 932, y + 66), "26211D", start=start)
            text(y, 48, str(index + 1), x=195, color=WARM_ORANGE, start=start)
            outcome = line.partition("→")[2].strip() or None
            text(y, 80, line, x=552, start=start, accent=outcome)
        if variant == "compare":
            radius = 34
            tips = [(830 + radius * math.sin(math.tau * i / 5),
                     523 - radius * math.cos(math.tau * i / 5)) for i in (0, 2, 4, 1, 3, 0)]
            trace(tips, reveal_mark, 15)
    elif formula:
        factors = re.fullmatch(r"(\d+)\s*×\s*(\d+)\s*=\s*\d+", formula)
        if factors and all(1 <= int(value) <= 14 for value in factors.groups()):
            rows, cols = map(int, factors.groups())
            space = min(35, 270 // max(rows, cols))
            left, top = 522 - (cols - 1) * space / 2, 773 - (rows - 1) * space / 2
            for row in range(rows):
                for col in range(cols):
                    x, y = left + col * space, top + row * space
                    draw(rectangle(x - 5, y - 5, x + 5, y + 5), WARM_ORANGE,
                         start=after_title + row * window // max(1, rows * 2))
            text(1170, 63, f"{rows}줄에 {cols}개씩 배열", color=MUTED_LABEL, start=reveal_mark)
        else:
            icon("grid")
        y = 1005 if factors else 835
        text(y, 158, formula, color=WARM_ORANGE,
             start=max(after_title, reveal_mark - window // 2), type_on=True)
        width = min(816, round(caption_width(formula) * 158 / CAPTION_FONT_SIZE))
        left, right, line_y = 522 - width // 2, 522 + width // 2, y + 85
        trace([(left, line_y + 2), (522, line_y - 2), (right, line_y)], reveal_mark, 12)
        if window:
            sparkle(min(917, right + 20), y - 49, reveal_mark + min(12, window))
    else:
        for index, line in enumerate(lines):
            text((845 if compact else 815) + round((index - (len(lines) - 1) / 2) * 117), 86, line,
                 start=after_title + index * window // 5)
        if title.endswith("란?"):
            radius = max(98, min(422, round(caption_width(title) * 83 / CAPTION_FONT_SIZE / 2) + 26))
            angles = [-1.7 + math.tau * 1.02 * step / 54 for step in range(55)]
            ring = [(522 + radius * math.cos(angle), headline_y + 72 * math.sin(angle)) for angle in angles]
            trace(ring, after_title, 18)
        if title == "소수란?":
            for left, right, label in ((203, 452, "1"), (592, 841, "자기 자신")):
                draw(rectangle(left, 1007, right, 1103), "26211D", start=reveal_mark)
                text(1054, 60, label, x=(left + right) // 2, color=WARM_ORANGE, start=reveal_mark)
    path.write_text(SUBTITLE_STYLES + "\n".join(events) + "\n", encoding="utf-8")


def landscape_overlays(path, kind, *, wide_card=False, preserve_geometry=False):
    original = path.read_text(encoding="utf-8")
    rows = original.replace("PlayResX: 1080", "PlayResX: 1920").replace(
        "PlayResY: 1920", "PlayResY: 1080").splitlines()
    scale_x = {"card": 1080 / 1920 if preserve_geometry else 1.28 if wide_card else 0.82,
               "caption": 0.73, "title": 1.05}[kind]
    anchor_x = 540 if kind == "caption" else 522

    def x_coord(x):
        return round(960 + (x - anchor_x) * scale_x)

    def y_coord(y):
        return round(y * 1080 / 1920)

    for index, row in enumerate(rows):
        if not row.startswith("Dialogue: "):
            continue
        fields = row.split(",", 9)
        text = fields[-1]
        if r"\p1" in text:
            tags, drawing = text.split("}", 1)
            if kind == "title":
                drawing = re.sub(r"(-?\d+) (-?\d+)", lambda m: f"{round(int(m[1])*1920/1080)} {y_coord(int(m[2]))}", drawing)
            else:
                drawing = re.sub(r"(-?\d+) (-?\d+)", lambda m: f"{x_coord(int(m[1]))} {y_coord(int(m[2]))}", drawing)
            text = tags + "}" + drawing
        else:
            text = re.sub(r"\\pos\((-?\d+),(-?\d+)\)", lambda m: fr"\pos({x_coord(int(m[1]))},{y_coord(int(m[2]))})", text)
        text = re.sub(r"\\clip\((-?\d+),(-?\d+),(-?\d+),(-?\d+)\)",
                      lambda m: fr"\clip({x_coord(int(m[1]))},{y_coord(int(m[2]))},{x_coord(int(m[3]))},{y_coord(int(m[4]))})", text)
        text = re.sub(r"\\fs(\d+)", lambda m: fr"\fs{max(1, round(int(m[1]) * 0.66))}", text)
        fields[-1] = text
        rows[index] = ",".join(fields)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def scene_filters(passage, frames, index, count, motion, captions, still=False, card=False, title=False,
                  video_format=SHORTS, *, private_fonts=False):
    zoom_photo = motion and still and not card and frames >= 45
    target = "1920:1080" if video_format == LONGFORM else "1080:1920"
    size = ("2560:1440" if video_format == LONGFORM else "1440:2560") if zoom_photo else target
    filters = [f"scale={size}:force_original_aspect_ratio=increase:force_divisible_by=2",
               f"crop={size}", "setsar=1", "fps=30"]
    suffix = ":fontsdir=fonts" if private_fonts else ""
    if card:
        filters.append(f"ass=card-{index:02d}.ass{suffix}")
    elif zoom_photo:
        eased = f"(1-cos(PI*min(on/{frames - 1},1)))/2"
        zoom_out = bool(re.search(r"전체|한눈|비교|마지막", passage)) or index % 2 == 1
        zoom = f"1.045-0.045*{eased}" if zoom_out else f"1+0.045*{eased}"
        filters.append(f"zoompan=z='{zoom}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'"
                       f":d=1:s={target.replace(':', 'x')}:fps=30")
    if captions and passage:
        filters.append(f"ass=caption-{index:02d}.ass{suffix}")
    if title:
        filters.append(f"ass=title-{index:02d}.ass{suffix}")
    filters.extend(["setsar=1", "format=yuv420p"])
    return ",".join(filters)


def read_plan(raw, seconds):
    raw = raw.strip()
    if raw.startswith("```") and raw.endswith("```"):
        raw = raw.split("\n", 1)[-1][:-3].strip()
    try:
        scenes = json.loads(raw)["scenes"]
        if not isinstance(scenes, list) or not 1 <= len(scenes) <= min(240, seconds * 2):
            raise ValueError
        queries = [scene["query"].strip() for scene in scenes]
        weights = [float(scene["seconds"]) for scene in scenes]
        if not all(1 <= len(query) <= 100 for query in queries):
            raise ValueError
        if not all(0 < weight <= 1000000 for weight in weights):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("장면 목록의 JSON 형식을 확인해 주세요.") from None
    total_frames = seconds * FPS
    minimum = FPS // 2
    available = total_frames - len(scenes) * minimum
    total_weight = sum(weights)
    boundary = 0
    result = []
    for index, query in enumerate(queries):
        end = round(available * sum(weights[:index + 1]) / total_weight)
        result.append((query, end - boundary + minimum))
        boundary = end
    return result


def get_json(request, timeout=20):
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def local_plan(script, seconds):
    data = json.dumps({
        "model": OLLAMA_MODEL, "prompt": prompt_for(script, seconds),
        "stream": False, "think": False, "format": "json", "options": {"temperature": 0.2},
    }).encode("utf-8")
    request = Request("http://127.0.0.1:11434/api/generate", data=data,
                      headers={"Content-Type": "application/json"})
    try:
        return get_json(request, timeout=300)["response"]
    except (URLError, TimeoutError):
        raise RuntimeError(
            f"Ollama를 실행하고 ollama pull {OLLAMA_MODEL} 를 완료해 주세요. "
            "ChatGPT에서 만든 장면 JSON을 붙여 넣어서 실행할 수도 있습니다."
        ) from None


def unrestricted_license(license_id, label, url, restrictions):
    if restrictions.strip():
        return None
    path = urlsplit(url)
    if path.hostname not in {"creativecommons.org", "www.creativecommons.org"}:
        return None
    deed = re.fullmatch(r"/publicdomain/(zero|mark)/1\.0(?:/(?:deed|legalcode)(?:\.[A-Za-z-]+)?)?/?",
                        path.path)
    if not deed:
        return None
    if license_id in {"cc0", "cc-zero"} and deed[1] == "zero":
        return "CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"
    if (license_id in {"pd", "pdm", "public-domain-mark"}
            and deed[1] == "mark"):
        return label or "Public Domain Mark 1.0", "https://creativecommons.org/publicdomain/mark/1.0/"
    return None


def subject_terms(text):
    words = re.findall(r"[^\W\d_]+", text.casefold())
    fillers = {"a", "an", "the", "of", "for", "in", "on", "with", "and", "at", "image", "video",
               "photo", "file", "jpg", "jpeg", "png", "webm", "mp4", "view", "footage", "abstract", "background"}
    return {word[:-1] if word.isascii() and len(word) > 3 and word.endswith("s")
            and not word.endswith("ss") else word
            for word in words if word not in fillers}


def subject_match(query, title):
    requested = subject_terms(query)
    if not requested:
        return False
    matched = requested & subject_terms(title)
    return len(matched) >= math.ceil(len(requested) * 0.8)


def pixabay_media(query, key, *, video=False):
    if not subject_terms(query):
        return []
    cache_key = ("video:" if video else "photo:") + query
    APP_DATA.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(APP_DATA / "licensed_pixabay.sqlite3")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS media (query TEXT PRIMARY KEY, expires REAL, hits TEXT)")
        cached = db.execute("SELECT hits FROM media WHERE query=? AND expires>?",
                            (cache_key, time.time())).fetchone()
        if cached:
            hits = json.loads(cached[0])
        else:
            params = {"key": key, "q": query[:100], "safesearch": "true", "per_page": 18,
                      "lang": "ko" if re.search(r"[가-힣]", query) else "en"}
            if not video:
                params["image_type"] = "photo"
            endpoint = "https://pixabay.com/api/videos/" if video else "https://pixabay.com/api/"
            try:
                hits = get_json(Request(endpoint + "?" + urlencode(params), headers={
                    "User-Agent": "ShortsMaker/1.0", "Accept": "application/json",
                }))["hits"]
            except HTTPError as error:
                error.close()
                if error.code in {400, 401, 403}:
                    raise ValueError(f"Pixabay가 검색 요청을 거부했습니다 (HTTP {error.code}). API 키를 확인해 주세요.") from None
                raise RuntimeError(f"Pixabay 검색 오류 (HTTP {error.code})") from None
            except (URLError, TimeoutError, KeyError, ValueError):
                raise RuntimeError("Pixabay 검색에 연결하지 못했습니다.") from None
            db.execute("DELETE FROM media WHERE expires<=?", (time.time(),))
            db.execute("INSERT OR REPLACE INTO media VALUES (?,?,?)",
                       (cache_key, time.time() + 86400, json.dumps(hits)))
    matches = []
    for hit in hits:
        tags = hit.get("tags", "")
        if not subject_match(query, tags):
            continue
        page_url = hit.get("pageURL", "")
        if urlsplit(page_url).scheme != "https" or urlsplit(page_url).hostname != "pixabay.com":
            continue
        if video:
            files = sorted(hit.get("videos", {}).values(), key=lambda item: (
                item.get("height", 0) < item.get("width", 0),
                abs(item.get("height", 0) - 1920)))
            urls = [item["url"] for item in files if item.get("url") and 0 < (item.get("size") or 0) <= MAX_CLIP_BYTES]
        else:
            urls = [hit[field] for field in ("largeImageURL", "webformatURL") if hit.get(field)]
        urls = [url for url in urls if urlsplit(url).scheme == "https"
                and urlsplit(url).hostname in {"pixabay.com", "cdn.pixabay.com"}]
        if urls:
            item = {"id": f"pixabay-{video}-{hit['id']}", "title": tags, "url": page_url,
                    "user": {"name": hit.get("user", "")}, "license": "Pixabay Content License",
                    "license_url": PIXABAY_LICENSE, "provider": "Pixabay", "alternate_urls": urls[1:]}
            if video:
                best = next((entry for entry in files if entry.get("url") == urls[0]), {})
                item["size"] = (best.get("width"), best.get("height"))
            else:
                item["size"] = (hit.get("imageWidth"), hit.get("imageHeight"))
            matches.append((item, urls[0]))
    return matches


def commons_media(query, *, video=False):
    if not subject_terms(query):
        return []
    media_type = "video" if video else "bitmap"
    search = f"{query} filetype:{media_type} incategory:CC-Zero|Public-domain-mark"
    params = urlencode({
        "action": "query", "generator": "search", "gsrsearch": search,
        "gsrnamespace": 6, "gsrlimit": 12, "prop": "imageinfo",
        "iiprop": "url|mime|size|extmetadata", "iiurlwidth": 1280,
        "iiextmetadatafilter": "License|LicenseShortName|LicenseUrl|Artist|Attribution|Restrictions",
        "format": "json", "formatversion": 2,
    })
    try:
        request = Request(f"https://commons.wikimedia.org/w/api.php?{params}",
                          headers={"User-Agent": WIKIMEDIA_AGENT, "Accept": "application/json"})
        result = get_json(request)
    except (URLError, TimeoutError, ValueError):
        raise RuntimeError("위키미디어 공용의 이미지 검색에 연결하지 못했습니다.") from None
    if "error" in result:
        raise RuntimeError("위키미디어 공용에서 검색 요청을 완료하지 못했습니다.")
    pages = result.get("query", {}).get("pages", [])
    candidates = []
    for page in sorted(pages, key=lambda item: item.get("index", 0)):
        title = page.get("title", "").removeprefix("File:")
        if not subject_match(query, title):
            continue
        info = next(iter(page.get("imageinfo", [])), {})
        valid_types = {"video/mp4", "video/webm", "video/ogg"} if video else {
            "image/jpeg", "image/png", "image/webp"}
        if info.get("mime") not in valid_types or info.get("size", 0) > MAX_CLIP_BYTES and video:
            continue
        meta = info.get("extmetadata", {})
        license_id = meta.get("License", {}).get("value", "").lower()
        label = meta.get("LicenseShortName", {}).get("value", "").strip()
        license_url = meta.get("LicenseUrl", {}).get("value", "")
        author_html = (meta.get("Attribution", {}).get("value")
                       or meta.get("Artist", {}).get("value", ""))
        author = " ".join(unescape(re.sub(r"<[^>]+>", " ", author_html)).split())
        license_record = unrestricted_license(license_id, label, license_url,
                                              meta.get("Restrictions", {}).get("value", ""))
        if not license_record:
            continue
        label, license_url = license_record
        link = info.get("url", "") if video else (info.get("thumburl") or info.get("url", ""))
        link_parts = urlsplit(link)
        if link_parts.scheme != "https" or link_parts.hostname not in WIKIMEDIA_MEDIA_HOSTS:
            continue
        page_url = info.get("descriptionurl", "")
        if urlsplit(page_url).hostname != "commons.wikimedia.org":
            continue
        item = {"id": f"commons-{page['pageid']}", "url": page_url,
                "title": title,
                "user": {"name": author}, "license": label, "license_url": license_url,
                "video": video, "size": (info.get("width"), info.get("height"))}
        original = info.get("url", "")
        original_parts = urlsplit(original)
        if (original != link and original_parts.scheme == "https"
                and original_parts.hostname == "upload.wikimedia.org"
                and info.get("size", 0) <= MAX_CLIP_BYTES):
            item["alternate_urls"] = [original]
        candidates.append((item, link))
    return candidates


def download(url, path):
    parts = urlsplit(url)
    photo = path.suffix.lower() == ".jpg"
    if not photo and parts.hostname == "cdn.pixabay.com" and not parts.query:
        url = urlunsplit(parts._replace(query="download=1"))
    request = Request(url, headers={"User-Agent": WIKIMEDIA_AGENT if parts.hostname in WIKIMEDIA_MEDIA_HOSTS
                                    else "ShortsMaker/1.0",
                                    "Accept": ("image/*" if photo else "video/*")
                                    + ",application/octet-stream;q=0.9"})
    with urlopen(request, timeout=20) as response:
        if response.headers.get_content_type() in {"text/html", "application/json"}:
            raise OSError("영상 파일 대신 웹페이지나 오류 응답을 받았습니다.")
        size = 0
        try:
            length = int(response.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length > MAX_CLIP_BYTES:
            raise OSError("영상 파일이 다운로드 크기 제한을 초과했습니다.")
        with path.open("wb") as file:
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_CLIP_BYTES:
                    raise OSError("영상 파일이 다운로드 크기 제한을 초과했습니다.")
                file.write(chunk)
        if not size or (length and size != length):
            raise OSError("영상 파일을 끝까지 받지 못했습니다.")


def download_stock(choices, path, provider, query, *, accept=None):
    errors = []
    for video, url in choices[:5]:
        for variant in dict.fromkeys([url, *video.get("alternate_urls", [])[:2]]):
            try:
                download(variant, path)
                if accept is not None and not accept(path):
                    break
                return video
            except HTTPError as error:
                error.close()
                errors.append(f"HTTP {error.code}")
                if error.code == 429:
                    raise RuntimeError(f"{provider} 영상 서버가 다운로드 요청을 제한했습니다 (HTTP 429).") from None
            except (URLError, TimeoutError, IncompleteRead):
                errors.append("네트워크 연결 실패 또는 시간 초과")
            except OSError as error:
                errors.append(error.strerror or str(error))
    reasons = ", ".join(dict.fromkeys(errors))
    raise RuntimeError(f"‘{query}’ 영상을 내려받지 못했습니다.\n{provider} 다운로드 오류 · {reasons}")


def find_ffmpeg():
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        raise RuntimeError("FFmpeg 설치가 필요합니다. 함께 제공된 실행 파일로 시작해 주세요.") from None


def image_signature(path, executable):
    """Fingerprint decoded RGB pixels so copies with different names or encodings match."""
    try:
        from PIL import Image, ImageOps
        with Image.open(path) as image:
            sample = ImageOps.exif_transpose(image).convert("RGB").resize((32, 32), Image.Resampling.LANCZOS)
            return sample.tobytes()
    except (ImportError, OSError, ValueError):
        result = subprocess.run([executable, "-v", "error", "-nostdin", "-i", str(path),
                                 "-vf", "scale=32:32:flags=lanczos", "-frames:v", "1",
                                 "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                                capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode == 0 and len(result.stdout) == 32 * 32 * 3:
            return result.stdout
        return None


def repeated_image(signature, previous):
    return signature is not None and any(
        signature == other or sum(abs(a - b) for a, b in zip(signature, other)) <= len(signature) * 4
        for other in previous
    )


class VideoEncodingError(RuntimeError):
    pass


def ffmpeg(executable, args, cwd, *, output=None):
    command = [executable, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args]
    options = {"cwd": cwd, "stderr": subprocess.PIPE, "encoding": "utf-8",
               "errors": "replace", "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    if output is None:
        result = subprocess.run(command, stdout=subprocess.DEVNULL, **options)
    else:
        # Python opens the output. FFmpeg only writes to its inherited standard output.
        with output.open("wb") as stream:
            result = subprocess.run([
                *command, "-f", "mp4", "-movflags", "+empty_moov+frag_keyframe+default_base_moof",
                "pipe:1",
            ], stdout=stream, **options)
    if result.returncode:
        raise VideoEncodingError(f"영상 처리 오류\n{result.stderr[-1500:]}")


class VideoQualityError(RuntimeError):
    pass


def check_export(executable, path, video_format, expected_frames, expected_audio, *, check_blank=False):
    """Decode the finished output before replacing the user's file."""
    try:
        filters = ["-vf", "blackdetect=d=1:pic_th=0.998:pix_th=0.025"] if check_blank else []
        result = subprocess.run(
            [executable, "-hide_banner", "-nostdin", "-nostats", "-xerror", "-i", str(path),
             "-map", "0:v:0", "-map", "0:a:0?", *filters, "-fps_mode", "passthrough",
             "-progress", "pipe:1", "-f", "null", "-"],
            capture_output=True, encoding="utf-8", errors="replace",
            timeout=max(60, expected_frames / FPS * 3),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VideoQualityError(f"완성 영상 검사 실패: {error}") from error
    input_streams = result.stderr.partition("Stream mapping:")[0]
    expected_size = "1920x1080" if video_format == LONGFORM else "1080x1920"
    video = next((line for line in input_streams.splitlines() if "Video:" in line), "")
    counts = re.findall(r"(?m)^frame=\s*(\d+)", result.stdout)
    if (result.returncode or "progress=end" not in result.stdout or not counts
            or int(counts[-1]) != expected_frames or not re.search(rf"\b{expected_size}\b", video)
            or ("Audio:" in input_streams) != expected_audio):
        raise VideoQualityError("완성 영상의 해상도, 프레임 수 또는 오디오가 제작 계획과 다릅니다.")
    if check_blank and "black_start:" in result.stderr:
        raise VideoQualityError("수학 영상에서 1초 이상 지속되는 검은 화면을 발견했습니다.")


def media_input(source):
    if Path(source).suffix.lower() in STILL_SUFFIXES:
        return ["-loop", "1", "-framerate", str(FPS), "-i", str(source)]
    return ["-stream_loop", "-1", "-i", str(source)]


def media_fit(item, video_format):
    width, height = item.get("size", (None, None))
    if not width or not height:
        return 1
    return int((width >= height) != (video_format == LONGFORM))


def split_inputs(paths, final_filter, video_format=SHORTS):
    count = len(paths)
    if video_format == LONGFORM:
        width = (1660 // count) // 2 * 2
        inputs, layers = [], []
        for index, path in enumerate(paths):
            inputs.extend(media_input(path))
            layers.append(f"[{index}:v:0]scale={width}:540:force_original_aspect_ratio=increase:"
                          f"force_divisible_by=2,crop={width}:540,setsar=1,fps=30,"
                          f"pad={width + 12}:540:6:0:0x0B1529[p{index}]")
        stack = "".join(f"[p{index}]" for index in range(count))
        layers.append(f"{stack}hstack=inputs={count},pad=1920:1080:(ow-iw)/2:235:0x0B1529,"
                      f"{final_filter}[out]")
        return [*inputs, "-filter_complex", ";".join(layers), "-map", "[out]"]
    height = (900 // count) // 2 * 2
    inputs, layers = [], []
    for index, path in enumerate(paths):
        inputs.extend(media_input(path))
        layers.append(f"[{index}:v:0]scale=928:{height}:force_original_aspect_ratio=increase:"
                      f"force_divisible_by=2,crop=928:{height},setsar=1,fps=30,"
                      f"pad=928:{height + 16}:0:0:0x0B1529[p{index}]")
    stack = "".join(f"[p{index}]" for index in range(count))
    layers.append(f"{stack}vstack=inputs={count},pad=1080:1920:76:"
                  f"{880 - (height + 16) * count // 2}:0x0B1529,{final_filter}[out]")
    return [*inputs, "-filter_complex", ";".join(layers), "-map", "[out]"]


def render_math_clip(spec, folder, video_format, frames, motion, preference, report):
    engines = render_engines(spec, preference)
    if not engines:
        return None
    worker = Path(__file__).with_name("shorts_math_render.py")
    sequential = bool(spec.get("step_times") or spec.get("continuous") or spec.get("speech_windows"))
    if sequential and not spec.get("continuous") and frames > 75 * FPS:
        return None
    for engine in engines:
        if importlib.util.find_spec(engine) is None or (engine == "plotly" and importlib.util.find_spec("kaleido") is None):
            continue
        name = {"manim": "Manim", "matplotlib": "Matplotlib", "plotly": "Plotly"}[engine]
        duration = frames / FPS if sequential else min(2.65 if motion else 0.25, frames / FPS)
        payload = {"engine": engine, "spec": spec, "horizontal": video_format == LONGFORM,
                   "duration": duration, "animate": motion}
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(worker.read_bytes() + encoded.encode("utf-8")).hexdigest()[:24]
        destination = folder / (digest + (".mp4" if engine == "manim" or spec["kind"] == "statistics" else ".gif"))
        def playable():
            if not destination.is_file() or not destination.stat().st_size:
                return False
            check = subprocess.run([find_ffmpeg(), "-v", "error", "-xerror", "-nostdin", "-i", str(destination),
                                    "-map", "0:v:0", "-frames:v", "1", "-progress", "pipe:1", "-f", "null", "-"],
                                   capture_output=True, timeout=15,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return check.returncode == 0 and bool(re.search(rb"(?m)^frame=\s*1\s*$", check.stdout))

        try:
            cached = playable()
        except (OSError, subprocess.TimeoutExpired):
            cached = False
        if cached:
            report(f"{name} 수학 장면 재사용")
            return destination
        destination.unlink(missing_ok=True)
        request = folder / f"{digest}.json"
        request.write_text(encoded, encoding="utf-8")
        report(f"{name} 수학 애니메이션 생성 중")
        env = {**os.environ, "MPLCONFIGDIR": str(folder)}
        if engine == "plotly":
            env.update({"TEMP": str(folder), "TMP": str(folder)})
        try:
            result = subprocess.run(
                [sys.executable, str(worker), str(request), str(destination)],
                cwd=folder, env=env, capture_output=True, timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0 and playable():
                report(f"{name} 수학 장면 생성 완료")
                return destination
        except (OSError, subprocess.TimeoutExpired):
            pass
        destination.unlink(missing_ok=True)
        report(f"{name} 장면 검사 실패 · 다음 렌더러로 재제작")
    report("수학 장면을 기본 벡터로 생성 중")
    return None


def scene_timeline(scenes, passages, edits, narration, video_format=SHORTS):
    limit = FORMAT_LIMITS[video_format]
    if narration:
        _, words, duration = narration
        if duration > limit:
            raise ValueError(f"{video_format} 내레이션은 {limit}초까지 사용할 수 있습니다.")
        cue_text = [[" ".join(lines) for lines, _ in subtitle_cues(passage)] for passage in passages]
        return align_script(cue_text, words, duration, FPS)
    result = []
    offset = 0
    for index, ((query, frames), passage) in enumerate(zip(scenes, passages)):
        edit = edits.get((index, query, passage), {})
        frames = round(edit["seconds"] * FPS) if edit.get("seconds") else frames
        result.append({"frames": frames, "offset": offset})
        offset += frames
    if not 5 * FPS <= offset <= limit * FPS:
        raise ValueError(f"{video_format} 장면 길이의 합계를 5~{limit}초로 맞춰 주세요.")
    return result


def structured_scene_layout(proof, seconds, source_script):
    passages, specs = proof
    passages = planned_display_passages(source_script, proof)
    weighted = any(row["kind"] in {"monte-carlo-pi", "parallelogram", "statistics"} for row in specs)
    weights = [max(55, len(text)) if weighted else 1 for text in passages]
    total = sum(weights)
    draft_key = hashlib.sha256(source_script.strip().encode("utf-8")).hexdigest()[:20]
    scenes = []
    end = elapsed = 0
    for weight, spec in zip(weights, specs):
        start = end
        elapsed += weight
        end = seconds * FPS * elapsed // total
        scenes.append((draft_key if spec["kind"] != "ordinary" else "", end-start))
    return scenes


def planned_display_passages(script, proof, *, with_voice=False):
    passages, specs = proof
    clt = all(spec.get("topic") == "clt" for spec in specs)
    if clt:
        try:
            validate_text(script)
        except MathVerificationError as error:
            if re.search(r"일치하지|성립하지|증명된 정리|틀렸|달라졌|양수여야", str(error)):
                if with_voice:
                    raise
                return passages
        return clt_stage_passages(script, passages)
    return narrated_stage_passages(script, passages) if with_voice else passages


def statistics_topic(spec):
    if spec["kind"] == "statistics":
        return spec["topic"]
    return "monte-carlo-pi" if spec["kind"] == "monte-carlo-pi" else None


def scene_preferences(spec, edit, presets):
    saved = presets.get(statistics_topic(spec), {})
    pace = edit.get("pace") or saved.get("pace")
    engine = edit.get("engine") or saved.get("engine")
    return {"pace": pace if pace in PACE_OPTIONS else None,
            "engine": engine if engine in ("Manim 우선", "Matplotlib 우선") else None}


def validate_scene_heading(heading, passage):
    checked = validate_text(heading, context=passage)
    if (not checked and heading not in passage
            and re.search(r"\d\s*%|(?:확률|평균|분산|표준편차)\s*(?:는|은|이|가|=)?\s*\d", heading)):
        raise MathVerificationError("장면 제목의 새 통계 수치를 검증할 수 없습니다.")


def verify_project(script, scenes, passages, edits, media, overrides, title, cards, report, *, rejected=None):
    report("렌더링 전 수학 검증 중")
    try:
        checked = validate_text(script)
    except MathVerificationError as error:
        raise MathVerificationError(f"대본의 수학 검증을 통과하지 못했습니다.\n\n{error}") from None
    if title and math_sensitive(title):
        try:
            checked += validate_text(title, context=script)
        except MathVerificationError as error:
            raise MathVerificationError(f"상단 제목을 확인해 주세요.\n\n{error}") from None
    numeric_engines = set()
    for index, ((query, _), passage) in enumerate(zip(scenes, passages)):
        key = (index, query, passage)
        edit = edits.get(key, {})
        try:
            concept = edit.get("concept", "")
            heading = edit.get("heading", "")
            is_math = math_sensitive(passage + " " + concept + " " + heading)
            if (media or overrides.get(key)) and is_math:
                raise MathVerificationError("직접 지정한 사진·영상 속 수학 내용을 확인할 수 없습니다. "
                                            "이 장면에서 파일 지정을 해제하면 검증된 수학 장면을 직접 그립니다.")
            if concept or (heading and math_sensitive(heading)):
                checked += validate_text("\n".join((passage, concept, heading)), context=script + "\n" + concept)
            if cards or concept or is_math:
                original = scene_math(passage, {})
                generated = scene_math(passage, edit) or original
                checked += validate_visual(generated, numeric_engines)
                if concept and original and generated and original["kind"] == generated["kind"] == "curve":
                    verify_same_graph(original, generated)
                if concept and original and generated and original["kind"] == generated["kind"] == "geometry":
                    verify_same_geometry(original, generated)
        except MathVerificationError as error:
            if rejected is None:
                raise MathVerificationError(f"장면 {index + 1}의 수학 검증을 통과하지 못했습니다.\n\n{error}") from None
            rejected[index] = str(error)
    extra = " · 교차 검산 " + ", ".join(sorted(numeric_engines)) if numeric_engines else ""
    report(f"수학 검증 · 확인 {checked}건{extra}")


def validate_rendered_visual(spec):
    if spec["kind"] == "formula" and spec.get("topic") != "rsa":
        lines = spec.get("latex_lines")
        expression = "\n".join(f"${line}$" for line in lines) if lines else "\n".join(spec["lines"])
        if validate_text(expression) == 0:
            raise MathVerificationError("화면에 표시할 수식을 확인할 수 없습니다.")
    else:
        validate_visual(spec)


def shared_visual_runs(scenes, passages, edits, overrides, cards):
    """Find consecutive uses of the same verified visual without guessing from keywords."""
    from itertools import groupby

    def visual(index):
        passage = passages[index]
        key = (index, scenes[index][0], passage)
        edit = edits.get(key, {})
        if overrides.get(key) or not (cards or edit.get("concept") or math_sensitive(passage)):
            return None
        spec = scene_math(passage, edit)
        if not spec or spec["kind"] not in {"geometry", "curve", "formula"}:
            return None
        if spec["kind"] == "formula" and len(spec["lines"]) != 1:
            return None
        return {**spec, "title": edit.get("heading") or spec["title"]}

    for spec, group in groupby(range(len(scenes)), key=visual):
        indices = list(group)
        if spec and len(indices) > 1:
            yield spec, indices


def automatic_direction(passages, scenes, edits):
    """Let a local model choose presentation settings, never the math or executable code."""
    entries = []
    allowed = {}
    for i, ((query, _), passage) in enumerate(zip(scenes, passages)):
        if len(entries) == 12:
            break
        edit = edits.get((i, query, passage), {})
        if edit.get("concept"):
            continue
        visual = scene_math(passage, edit)
        if visual and visual["kind"] in {"curve", "geometry", "formula"}:
            allowed[i] = visual["kind"]
            entries.append({"scene": i, "visual": visual["kind"], "narration": passage[:400]})
    if not entries:
        return {}
    prompt = (
        "Choose presentation only for these verified scenes. Return JSON object with a scenes list. "
        "Each item: scene (existing integer), engine (manim or matplotlib), "
        "motion (animate or hold), focus (exact short substring of narration, or empty). "
        "Prefer Manim for geometry and step-by-step equations, Matplotlib for graphs. "
        "Never include equations, claims, code, other keys, or new scenes. Data follows.\n"
        + json.dumps(entries, ensure_ascii=False)
    )
    payload = json.dumps({"model": OLLAMA_MODEL, "prompt": prompt, "stream": False, "think": False,
                          "format": "json", "options": {"temperature": 0, "num_predict": 650}}).encode("utf-8")
    request = Request("http://127.0.0.1:11434/api/generate", data=payload,
                      headers={"Content-Type": "application/json"})
    try:
        response = json.loads(get_json(request, timeout=25)["response"])["scenes"]
    except (OSError, ValueError, TypeError, KeyError):
        return {}
    if not isinstance(response, list):
        return {}
    selected = {}
    for row in response[:len(entries)]:
        if not isinstance(row, dict) or type(row.get("scene")) is not int or row["scene"] not in allowed:
            continue
        i = row["scene"]
        engine = row.get("engine")
        if engine not in ("manim", "matplotlib") or (engine == "matplotlib" and allowed[i] == "geometry"):
            continue
        keyword = row.get("focus", "")
        selected[i] = {
            "engine": "Manim 우선" if engine == "manim" else "Matplotlib 우선",
            "motion": row.get("motion") != "hold",
            "focus": keyword if isinstance(keyword, str) and 0 < len(keyword) <= 32 and keyword in passages[i] else "",
        }
    return selected


def render(output, scenes, media, seconds, report, **settings):
    try:
        return render_attempt(output, scenes, media, seconds, report, **settings)
    except (VideoQualityError, VideoEncodingError) as error:
        if settings.get("math_engine") == "기본 벡터":
            raise
        report(f"{error} 기본 벡터로 다시 제작하고 검사합니다.")
        return render_attempt(output, scenes, media, seconds, report,
                              **{**settings, "math_engine": "기본 벡터", "quality_recovery": str(error)})


def render_attempt(output, scenes, media, seconds, report, *,
           script="", motion=False, captions=False, cards=False, overrides=None, pixabay_key="",
           title=None, edits=None, narration=None, include_voice=True, preview_index=None,
           asset_cache=None, cache_dir=None, video_format=SHORTS, math_engine=MATH_ENGINES[0],
           quality_recovery="", presets=None, structured_preview=False):
    def duplicate_heading(value):
        normalize = lambda text: re.sub(r"[^\w]+", "", text).casefold()
        return bool(value and headline and normalize(value) == normalize(headline))

    output = output.resolve()
    temp_output = output.with_name(f".shorts-{uuid.uuid4().hex}.mp4")
    sources = []
    constructions = []
    rendered_visuals = []
    used = set()
    image_signatures = []
    if media:
        count = min(len(media), seconds * 2)
        scenes = [("", ((index + 1) * seconds * FPS // count)
                   - (index * seconds * FPS // count)) for index in range(count)]
    original_script = script
    presets = presets or {}
    script, repair_notes, proof = repair_script(script, title=title or "")
    if original_script.strip() and not script.strip() and repair_notes:
        raise MathVerificationError("영상에 사용할 수 있는 검증된 대본 내용이 없습니다. 원래 대본을 확인해 주세요.")
    if repair_notes:
        media, overrides = [], {}
        if not proof:
            edits = {}
            scenes = [("", frames) for _, frames in scenes]
        if narration and not proof and spoken_characters(original_script) != spoken_characters(script):
            raise MathVerificationError("검증 과정에서 대본의 수학 내용이 수정됐습니다. 보정한 내용과 같은 녹음을 사용해 주세요.")
    if proof:
        passages, specs = proof
        count = len(passages)
        if preview_index is not None and not structured_preview:
            preview_index = min(count - 1, preview_index * count // max(1, len(scenes)))
        scenes = structured_scene_layout(proof, seconds, original_script)
    else:
        passages = scene_texts(script, len(scenes), video_format)
        specs = []
    custom_headline = (title or "").strip()
    headline = video_headline(script, custom_headline) if title is not None else ""
    if proof and not custom_headline and title is not None:
        headline = specs[0]["title"]
    overrides = overrides or {}
    edits = edits or {}
    overrides, edits = dict(overrides), dict(edits)
    text_only_indices = set()
    rejected = {}
    if proof:
        for i, (passage, spec) in enumerate(zip(passages, specs)):
            if spec["kind"] == "statistics":
                try:
                    validate_statistics_scene(spec)
                except ValueError as error:
                    raise MathVerificationError(f"장면 {i+1}의 통계 데이터 검증 실패: {error}") from error
            key = (i, scenes[i][0], passage)
            if key in edits and spec["kind"] != "ordinary":
                edit = dict(edits[key])
                edit.pop("concept", None)
                if edit.get("heading"):
                    try:
                        validate_scene_heading(edit["heading"], passage)
                    except MathVerificationError as error:
                        edit.pop("heading", None)
                        repair_notes.append(f"장면 {i+1} · 확인되지 않은 장면 제목 생략: {error}")
                edits[key] = edit
            if spec["kind"] == "ordinary":
                try:
                    validate_visual(scene_math(passage, {}))
                except MathVerificationError as error:
                    text_only_indices.add(i)
                    repair_notes.append(f"장면 {i + 1} · 확인되지 않은 도형·그래프 생략: {error}")
    if custom_headline and math_sensitive(custom_headline):
        try:
            validate_text(custom_headline, context=script)
        except MathVerificationError as error:
            raise MathVerificationError(f"제목란의 수학 내용을 확인해 주세요.\n\n{error}") from None
    if not custom_headline and headline and math_sensitive(headline):
        try:
            validate_text(headline, context=script)
        except MathVerificationError as error:
            headline = "수학 설명"
            repair_notes.append(f"상단 제목을 기본 제목으로 교체했습니다. {error}")
    if not proof:
        verify_project(script, scenes, passages, edits, media, overrides, "", cards, report, rejected=rejected)
    for i, error in rejected.items():
        key = (i, scenes[i][0], passages[i])
        edits.pop(key, None)
        overrides.pop(key, None)
        repair_notes.append(f"장면 {i + 1} · 검증을 통과한 원래 대본으로 장면을 다시 구성했습니다. {error}")
        try:
            validate_visual(scene_math(passages[i], {}))
        except MathVerificationError:
            text_only_indices.add(i)
    if repair_notes:
        report("검증된 내용으로 자동 보정해 제작 중")
    if narration and proof:
        try:
            validate_text(original_script)
        except MathVerificationError as error:
            if re.search(r"일치하지|성립하지|증명된 정리|틀렸|달라졌|양수여야", str(error)):
                raise MathVerificationError(f"녹음 대본의 수학 내용을 확인해 주세요.\n{error}") from None
        display_passages = planned_display_passages(original_script, proof, with_voice=True)
        report("원래 녹음의 발화에 검증된 시각화 장면을 정렬합니다.")
    else:
        display_passages = planned_display_passages(original_script, proof) if proof else passages
    timeline = scene_timeline(scenes, display_passages, edits, narration, video_format)
    if preview_index is not None and not 0 <= preview_index < len(scenes):
        raise ValueError("미리 볼 장면을 선택해 주세요.")
    executable = find_ffmpeg()
    direction = (automatic_direction(passages, scenes, edits)
                 if math_engine == MATH_ENGINES[0] and not (proof or media) else {})
    if direction:
        report("검증된 장면에 로컬 AI 연출을 적용합니다.")
    manual_sources = {}
    for index, ((query, _), passage) in enumerate(zip(scenes, passages)):
        if index in rejected:
            continue
        paths = overrides.get((index, query, passage)) or ([media[index]] if media else ())
        if not paths:
            continue
        unique = []
        for name in paths:
            path = Path(name).resolve()
            if path.suffix.lower() in STILL_SUFFIXES:
                signature = image_signature(path, executable)
                if repeated_image(signature, image_signatures):
                    continue
                if signature is not None:
                    image_signatures.append(signature)
            unique.append(path)
        manual_sources[index] = unique
    search_results = {}
    try:
        workspace = tempfile.TemporaryDirectory(prefix=".shorts-work-", dir=output.parent)
    except PermissionError:
        raise RuntimeError("선택한 저장 폴더에 작업 파일을 만들 수 없습니다.") from None
    with workspace as temp:
        work = Path(temp)
        try:
            font_source = find_font_directory()
            if font_source:
                (work / "fonts").mkdir()
                for filename in FONT_NAMES:
                    shutil.copyfile(font_source / filename, work / "fonts" / filename)
            temp_output.touch(exist_ok=False)
            concat = []
            shared_clips = {}
            if proof:
                for first, spec in enumerate(specs):
                    kind = spec["kind"]
                    if spec.get("stage") != 0 or kind not in {"rearrangement", "parallelogram", "statistics"}:
                        continue
                    stages = spec.get("stages", range(4))
                    indices = range(first, first + len(stages))
                    expected_stages = stages if kind == "parallelogram" else range(len(stages))
                    group = specs[first:first + len(stages)]
                    if len(group) != len(stages) or any(
                            row["kind"] != kind or row.get("stages") != spec.get("stages") or row["stage"] != stage
                            for row, stage in zip(group, expected_stages)):
                        continue
                    if preview_index is not None and preview_index not in indices:
                        continue
                    origin = timeline[first]["offset"]
                    group_edits = [edits.get((i, scenes[i][0], passages[i]), {}) for i in indices]
                    preferences = [scene_preferences(spec, edit, presets) for edit in group_edits]
                    engine = next((item["engine"] for edit in group_edits
                                   if (item := scene_preferences(spec, edit, {}))["engine"]), None)
                    engine = engine or preferences[0]["engine"]
                    if math_engine != MATH_ENGINES[0]:
                        engine = math_engine
                    continuous_spec = {**spec, "continuous": True,
                                       "title": "" if duplicate_heading(spec["title"]) or (kind == "statistics" and headline)
                                       else spec["title"],
                                       "stage_paces": {str(j): item["pace"] for j, item in enumerate(preferences) if item["pace"]},
                                       "speech_windows": [timeline[i].get("speech", []) for i in indices],
                                       "step_times": [(timeline[i]["offset"] - origin) / FPS for i in indices]}
                    clip = render_math_clip(continuous_spec, cache_dir or work, video_format,
                                            sum(timeline[i]["frames"] for i in indices), motion, engine or math_engine, report)
                    if clip:
                        shared_clips.update({i: (clip, timeline[i]["offset"] - origin) for i in indices})
            elif not (media or text_only_indices) and math_engine != "기본 벡터":
                for spec, indices in shared_visual_runs(scenes, passages, edits, overrides, cards):
                    if preview_index is not None and preview_index not in indices:
                        continue
                    length = sum(timeline[i]["frames"] for i in indices)
                    if length > 75 * FPS:
                        continue
                    try:
                        validate_rendered_visual(spec)
                    except MathVerificationError:
                        continue
                    clip = render_math_clip({**spec, "continuous": True,
                                             "title": "" if duplicate_heading(spec["title"]) else spec["title"]},
                                            cache_dir or work, video_format,
                                            length, motion, "Manim 우선", report)
                    if clip and clip.suffix == ".mp4":
                        rendered_visuals.append(spec)
                        start = timeline[indices[0]]["offset"]
                        shared_clips.update({i: (clip, timeline[i]["offset"] - start) for i in indices})
            for index, ((query, _), passage) in enumerate(zip(scenes, passages)):
                if preview_index is not None and index != preview_index:
                    continue
                timing = timeline[index]
                caption_passage = display_passages[index]
                presentation = direction.get(index, {})
                scene_motion = motion and presentation.get("motion", True)
                frames = timing["frames"]
                scene_key = (index, query, passage)
                edit = edits.get(scene_key, {})
                spoken_passage = latex_caption(caption_passage)
                keyword = edit.get("keyword") or presentation.get("focus", "")
                focus_at = focus_frame(spoken_passage, keyword, timing.get("character_frames", []))
                if focus_at is None and keyword:
                    # The silent draft uses the keyword's position in the original passage.
                    characters = spoken_characters(spoken_passage)
                    focus_at = focus_frame(spoken_passage, keyword,
                                           [round(i * frames / max(1, len(characters))) for i in range(len(characters))])
                report(f"장면 {index + 1}/{len(scenes)} 처리 중" + (f" · {query}" if query and not proof else ""))
                paths = manual_sources.get(index)
                fixed_source = bool(paths)
                use_verified_card = cards or repair_notes or edit.get("concept") or math_sensitive(passage)
                card = (scene_card(passage, script, edit)
                        if use_verified_card and (not media or index in rejected) and not fixed_source else None)
                structured = bool(proof and specs[index]["kind"] != "ordinary")
                if structured:
                    spec = {**specs[index], "pace": scene_preferences(specs[index], edit, presets)["pace"]}
                    stage_title = (("정사각형과 원", "점이 원 안에 들어갈 확률", "무작위 표본으로 계산")[spec["stage"]]
                                   if spec["kind"] == "monte-carlo-pi" else spec["title"])
                    if spec["kind"] == "statistics" and headline:
                        stage_title = ""
                    card = (stage_title, spec, spec["kind"])
                    if spec["kind"] == "statistics":
                        report(f"장면 {index + 1} · {spec['title']} 계산: {spec['engine']}")
                    if spec["kind"] == "monte-carlo-pi":
                        numerical = " · NumPy 교차 검산" if spec["numpy_checked"] else ""
                        report(f"장면 {index + 1} · 몬테카를로 벡터 렌더링{numerical}")
                elif index in text_only_indices:
                    card = fallback_card(passage, query, script)
                elif repair_notes and not passage:
                    card = ("", [])
                if paths == []:
                    card = fallback_card(passage, query, script)
                if math_sensitive(passage) and not card:
                    card = fallback_card(passage, query, script)
                continuous_clip, clip_offset = shared_clips.get(index, (None, 0))
                math_clip = continuous_clip
                if continuous_clip and not card:
                    card = native_math_card(scene_math(passage, edit))
                if continuous_clip and not proof:
                    current_visual = scene_math(passage, edit)
                    if current_visual and current_visual["kind"] in {"curve", "geometry"}:
                        constructions.append((index + 1, geogebra_commands(current_visual)))
                positions = None
                step_headings = ()
                step_accents = ()
                displayed_equation = ""
                voiced_curve = False
                if card and not (index in text_only_indices or structured or continuous_clip):
                    spec = scene_math(passage, edit)
                    if spec is None and not (media or fixed_source or edit.get("concept") or edit.get("heading")):
                        spec = rsa_visual(passage, script)
                    if spec:
                        try:
                            validate_rendered_visual(spec)
                        except MathVerificationError as error:
                            repair_notes.append(f"장면 {index + 1} · 검증되지 않은 화면 표현 생략: {error}")
                            card = fallback_card(passage, "", script)
                            spec = None
                    if spec:
                        rendered_visuals.append(spec)
                        if spec["kind"] == "geometry":
                            card = native_math_card(spec)
                        if spec["kind"] in {"formula", "proof"} and len(spec["lines"]) > 1:
                            characters = timing.get("character_frames")
                            if characters is None:
                                characters = silent_step_positions(passage, frames)
                            anchors = [focus_frame(spoken_passage, step, characters)
                                       for step in spec["lines"]]
                            if timing.get("speech"):
                                anchors = [anchor if anchor is not None else marker for anchor, marker in
                                           zip(anchors, speech_markers(timing["speech"], len(anchors), FPS))]
                            positions = step_frames(frames, len(spec["lines"]), anchors)
                            spec = {**spec, "step_times": [frame / FPS for frame in positions]}
                            card = native_math_card(spec)
                            step_headings = spec.get("headings", ())
                            step_accents = [latex_plain(parts[1]).replace("/", "÷") if parts else None
                                            for parts in spec.get("operation_pieces", ())]
                            if spec["kind"] == "formula":
                                displayed_equation = spec["lines"][0]
                        if spec["kind"] in {"curve", "geometry"}:
                            constructions.append((index + 1, geogebra_commands(spec)))
                        if spec["kind"] == "curve" and timing.get("speech"):
                            spec = {**spec, "speech_windows": [timing["speech"]]}
                            voiced_curve = True
                        if edit.get("heading"):
                            spec = {**spec, "title": edit["heading"]}
                        if duplicate_heading(spec["title"]):
                            spec = {**spec, "title": ""}
                        math_clip = render_math_clip(spec, cache_dir or work, video_format, frames,
                                                     scene_motion, presentation.get("engine", math_engine), report)
                if fixed_source:
                    source = paths[0]
                    sources.extend(f"장면 {index + 1} | {path.name} | 사용자가 CC0 또는 전 세계 퍼블릭 도메인 확인"
                                   for path in paths)
                elif not card:
                    item = None
                    asset_key = (scene_key, bool(pixabay_key), video_format)
                    saved = asset_cache.get(asset_key) if asset_cache is not None else None
                    def accept_image(path):
                        signature = image_signature(path, executable)
                        if signature is None or repeated_image(signature, image_signatures):
                            return False
                        image_signatures.append(signature)
                        return True

                    if (saved and Path(saved[1]).is_file() and saved[0]["id"] not in used
                            and (Path(saved[1]).suffix.lower() not in STILL_SUFFIXES or accept_image(saved[1]))):
                        item, source = saved[0], Path(saved[1])
                    routes = [("Wikimedia Commons", True), ("Wikimedia Commons", False)]
                    if pixabay_key:
                        routes = [("Pixabay", True), ("Pixabay", False), *routes]
                    for provider, is_video in (() if item else routes):
                        cache_key = (provider, query, is_video)
                        try:
                            if cache_key not in search_results:
                                search_results[cache_key] = (pixabay_media(query, pixabay_key, video=is_video)
                                                             if provider == "Pixabay"
                                                             else commons_media(query, video=is_video))
                            choices = sorted((choice for choice in search_results[cache_key] if choice[0]["id"] not in used),
                                             key=lambda choice: media_fit(choice[0], video_format))
                            if choices:
                                source = ((cache_dir / uuid.uuid4().hex).with_suffix(".webm" if is_video else ".jpg")
                                          if cache_dir else work / ("source.webm" if is_video else "source.jpg"))
                                item = download_stock(choices, source, provider, query,
                                                      accept=None if is_video else accept_image)
                                if asset_cache is not None and cache_dir is not None:
                                    asset_cache[asset_key] = (item, source)
                                break
                        except RuntimeError:
                            search_results.setdefault(cache_key, [])
                    if item:
                        used.add(item["id"])
                        sources.append(" | ".join(part for part in (
                            item.get("provider", "Wikimedia Commons"), item["title"], item["user"]["name"], item["url"],
                            item["license"], item["license_url"], "세로 영상으로 편집",
                        ) if part))
                    else:
                        card = fallback_card(passage, query, script)
                if card and not math_clip:
                    report(f"장면 {index + 1}/{len(scenes)} · 설명 카드")
                    card_heading = edit.get("heading") or card[0]
                    if duplicate_heading(card_heading):
                        card = ("", *card[1:])
                        card_heading = ""
                    write_card(work / f"card-{index:02d}.ass", card, frames, scene_motion,
                               heading=card_heading, focus_at=focus_at, step_positions=positions,
                               step_headings=step_headings, step_accents=step_accents, speech=timing.get("speech", ()))
                elif structured and edit.get("heading") and not duplicate_heading(edit["heading"]):
                    scene_title = ass_text(edit["heading"])
                    line = (f"Dialogue: 2,{subtitle_time(0)},{subtitle_time(frames)},Caption,,0,0,0,,"
                            + fr"{{\an5\pos(522,480)\fs52\c&H{PAPER_WHITE}&}}{scene_title}")
                    (work / f"card-{index:02d}.ass").write_text(SUBTITLE_STYLES + line + "\n", encoding="utf-8")
                persistent_hook = structured and spec.get("topic") == "clt"
                if structured and video_format == SHORTS and (persistent_hook or (index == 0 and motion)):
                    preview = None
                    if spec["kind"] == "statistics":
                        preview = statistics_hook(spec)
                    elif spec["kind"] == "monte-carlo-pi":
                        limit = max(row.get("count", 0) for row in specs if row["kind"] == "monte-carlo-pi")
                        if limit:
                            hits = sum(hit for _, _, hit in monte_carlo_points(limit, spec["seed"]))
                            preview = (f"점 {limit:,}개로 구한 π ≈ {4*hits/limit:.4f}", [])
                    if preview:
                        hook = work / "statistics-hook.ass"
                        write_card(hook, ("", {"preview": preview, "persistent": persistent_hook}, "statistics-hook"),
                                   frames, False)
                        overlay = work / f"card-{index:02d}.ass"
                        if overlay.is_file():
                            events = [line for line in hook.read_text(encoding="utf-8").splitlines()
                                      if line.startswith("Dialogue:")]
                            with overlay.open("a", encoding="utf-8") as output_events:
                                output_events.write("\n".join(events) + "\n")
                        else:
                            hook.replace(overlay)
                conclusion = ""
                if structured and video_format == SHORTS and not edit.get("heading"):
                    if spec["kind"] == "statistics" and spec["stage"] == len(spec["stages"])-1:
                        conclusion = statistics_conclusion(spec)
                    elif spec["kind"] == "monte-carlo-pi" and spec.get("count") and (
                            index+1 == len(specs) or specs[index+1]["kind"] != "monte-carlo-pi"):
                        count = spec["count"]
                        inside = sum(hit for _, _, hit in monte_carlo_points(count, spec["seed"]))
                        conclusion = f"원주율과의 차이  ·  {abs(4*inside/count-math.pi):.4f}"
                if conclusion:
                    ending = work / "statistics-conclusion.ass"
                    write_card(ending, ("", {"conclusion": conclusion}, "statistics-conclusion"),
                               frames, False)
                    overlay = work / f"card-{index:02d}.ass"
                    if overlay.is_file():
                        with overlay.open("a", encoding="utf-8") as stream:
                            stream.writelines(line for line in ending.read_text(encoding="utf-8").splitlines(keepends=True)
                                              if line.startswith("Dialogue:"))
                    else:
                        ending.replace(overlay)
                segment = f"scene-{index:02d}.mp4"
                if captions and caption_passage:
                    write_subtitles(work / f"caption-{index:02d}.ass", caption_passage, frames, timing.get("ranges"),
                                    displayed_equation=displayed_equation)
                if headline:
                    write_headline(work / f"title-{index:02d}.ass", headline, frames, media=not bool(card))
                for kind in ("card", "caption", "title"):
                    overlay = work / f"{kind}-{index:02d}.ass"
                    if overlay.is_file():
                        if font_source:
                            overlay.write_text(overlay.read_text(encoding="utf-8").replace(
                                "Style: Caption,Malgun Gothic,", f"Style: Caption,{TEXT_FAMILY},"), encoding="utf-8")
                        if video_format == LONGFORM:
                            landscape_overlays(overlay, kind, wide_card=bool(card and len(card) == 3),
                                               preserve_geometry=bool(card and len(card) == 3 and
                                                                      (card[2].startswith("geometry-") or proof)))
                split = fixed_source and len(paths) > 1
                still = not card and not split and source.suffix.lower() in STILL_SUFFIXES
                video_filter = scene_filters(caption_passage, frames, index, len(scenes),
                                             motion and not split and not math_clip, captions, still,
                                             (work / f"card-{index:02d}.ass").is_file(), bool(headline), video_format,
                                             private_fonts=bool(font_source))
                if math_clip and not continuous_clip:
                    delay = 0 if positions or voiced_curve or focus_at is None or not motion else max(0, (focus_at - 18) / FPS)
                    delay = min(delay, max(0, frames / FPS - 1.6))
                    video_filter = (f"tpad=start_mode=clone:start_duration={delay:.3f}:stop_mode=clone:"
                                    f"stop_duration={frames / FPS:.3f}," + video_filter)
                if split:
                    input_args = split_inputs(paths, video_filter, video_format)
                else:
                    canvas = "1920x1080" if video_format == LONGFORM else "1080x1920"
                    if math_clip:
                        inputs = (["-ignore_loop", "1"] if math_clip.suffix == ".gif" else [])
                        if continuous_clip:
                            inputs.extend(["-ss", f"{clip_offset / FPS:.6f}"])
                            video_filter = f"tpad=stop_mode=clone:stop_duration={2 / FPS:.6f}," + video_filter
                        inputs.extend(["-i", str(math_clip)])
                    elif card:
                        inputs = ["-f", "lavfi", "-i", f"color=c=0x0C0E12:s={canvas}:r=30"]
                    else:
                        inputs = media_input(source)
                    input_args = [*inputs, "-map", "0:v:0", "-vf", video_filter]
                ffmpeg(executable, [
                    *input_args, "-an",
                    "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "22", *(["-bf", "0"] if narration and include_voice else []),
                ], work, output=work / segment)
                concat.append(f"file '{segment}'")
            (work / "join.txt").write_text("\n".join(concat) + "\n", encoding="utf-8")
            report("MP4 저장 중")
            join_args = ["-f", "concat", "-safe", "1", "-i", str(work / "join.txt")]
            if narration and include_voice:
                voice_path = narration[0]
                start = 0 if preview_index is None else timeline[preview_index]["offset"]
                duration = (sum(row["frames"] for row in timeline) if preview_index is None
                            else timeline[preview_index]["frames"])
                join_args.extend(["-ss", f"{start / FPS:.6f}", "-i", str(voice_path),
                                  "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                                  "-c:a", "aac", "-ar", "48000", "-b:a", "128k", "-af", "apad",
                                  "-t", f"{duration / FPS:.6f}"])
            else:
                join_args.extend(["-c", "copy"])
            ffmpeg(executable, join_args, work, output=temp_output)
            report("화면에 사용한 수학 장면 재검증 중")
            for visual in rendered_visuals:
                validate_rendered_visual(visual)
            if proof and repair_script(original_script, title=title or "")[2] != proof:
                raise MathVerificationError("자동 구성한 수학 장면의 재검증 결과가 일치하지 않습니다.")
            report("완성 영상 검증 중 · 해상도, 프레임, 오디오")
            expected_frames = (sum(row["frames"] for row in timeline) if preview_index is None
                               else timeline[preview_index]["frames"])
            check_export(executable, temp_output, video_format, expected_frames, bool(narration and include_voice),
                         check_blank=bool((proof or rendered_visuals) and not sources))
            os.replace(temp_output, output)
            credit = output.with_suffix(".sources.txt")
            credit.write_text("미디어 출처\n\n" + ("\n".join(sources) if sources else "외부 미디어 사용 없음")
                              + "\n", encoding="utf-8")
            geogebra = output.with_suffix(".geogebra.txt")
            if constructions:
                geogebra.write_text("\n\n".join(f"장면 {index}\n" + "\n".join(commands)
                                                for index, commands in constructions) + "\n", encoding="utf-8")
            else:
                geogebra.unlink(missing_ok=True)
            audit = output.with_suffix(".math-edits.txt")
            quality_notes = [f"영상 재제작 · 기본 벡터로 교체 후 재검사 통과\n{quality_recovery}"] if quality_recovery else []
            if repair_notes or quality_notes:
                audit.write_text("\n\n".join(["자동 보정과 검증", *repair_notes, *quality_notes,
                                               "원본 대본\n" + original_script,
                                               "제작 대본\n" + "\n".join(display_passages)]) + "\n", encoding="utf-8")
            else:
                audit.unlink(missing_ok=True)
        except PermissionError:
            raise RuntimeError(
                "파일을 저장할 권한이 없거나 기존 영상이 열려 있습니다. "
                "영상 플레이어를 닫거나 다른 파일 이름 또는 폴더를 선택해 주세요."
            ) from None
        finally:
            temp_output.unlink(missing_ok=True)


class App:
    def __init__(self, root):
        self.root = root
        self.media = ()
        self.overrides = {}
        self.edits = {}
        self.statistics_presets = {}
        self.narration = None
        self.preview_folder = None
        self.asset_cache = {}
        self.busy = False
        self.pending_plan = None
        self.draft = APP_DATA / "draft.json"
        root.title("확률·통계 영상 만들기")
        root.geometry("740x720")
        root.minsize(610, 590)
        form = ttk.Frame(root, padding=20)
        form.pack(fill="both", expand=True)
        ttk.Label(form, text="제목").pack(anchor="w")
        self.top_title = ttk.Entry(form)
        self.top_title.pack(fill="x", pady=(4, 3))
        ttk.Label(form, text="영상 상단에 고정됩니다. 비워 두면 자동으로 제목을 만듭니다.").pack(
            anchor="w", pady=(0, 12))
        ttk.Label(form, text="영상 대본").pack(anchor="w")
        self.script = tk.Text(form, height=8, wrap="word", undo=True)
        self.script.pack(fill="both", expand=True, pady=(4, 12))
        settings = ttk.Frame(form)
        settings.pack(fill="x")
        self.video_format = tk.StringVar(value=SHORTS)
        format_picker = ttk.Combobox(settings, textvariable=self.video_format, state="readonly",
                                     values=(SHORTS, LONGFORM), width=7)
        format_picker.pack(side="left", padx=(0, 8))
        format_picker.bind("<<ComboboxSelected>>", self.format_changed)
        self.auto_seconds = tk.BooleanVar(value=True)
        self.planned_length = None
        ttk.Checkbutton(settings, text="길이 자동", variable=self.auto_seconds,
                        command=self.format_changed).pack(side="left")
        self.seconds = tk.StringVar(value="45")
        self.length_box = ttk.Spinbox(settings, from_=5, to=59, width=6, textvariable=self.seconds,
                                       state="readonly", command=self.format_changed)
        self.length_box.pack(side="left", padx=5)
        self.length_box.bind("<FocusOut>", self.manual_length_changed)
        self.length_box.bind("<Return>", self.manual_length_changed)
        self.format_note = ttk.Label(settings, text="초 · 9:16")
        self.format_note.pack(side="left")
        ttk.Label(form, text="장면 계획 · 대본을 입력하면 자동 작성됩니다").pack(anchor="w", pady=(14, 0))
        self.plan = tk.Text(form, height=7, wrap="word", undo=True)
        self.plan.pack(fill="both", expand=True, pady=(4, 8))
        actions = ttk.Frame(form)
        actions.pack(fill="x")
        ttk.Button(actions, text="ChatGPT용 요청 복사", command=self.copy_prompt).pack(side="left")
        ttk.Button(actions, text="Ollama로 구성", command=self.plan_with_ollama).pack(side="left", padx=(6, 0))
        ttk.Button(actions, text="내 영상·사진 선택", command=self.choose_media).pack(side="left", padx=6)
        ttk.Button(actions, text="선택 지우기", command=self.clear_media).pack(side="left")
        self.go = ttk.Button(actions, text="MP4 만들기", command=self.start)
        self.go.pack(side="right")
        self.media_label = ttk.Label(form, text="CC0 · 퍼블릭 도메인 자료와 자체 설명 카드")
        self.media_label.pack(anchor="w", pady=(6, 0))
        options = ttk.Frame(form)
        options.pack(fill="x", pady=(8, 0))
        self.motion = tk.BooleanVar(value=True)
        self.captions = tk.BooleanVar(value=True)
        self.cards = tk.BooleanVar(value=True)
        ttk.Checkbutton(options, text="장면 효과·전환", variable=self.motion).pack(side="left")
        ttk.Checkbutton(options, text="대본 자막", variable=self.captions).pack(side="left", padx=12)
        ttk.Checkbutton(options, text="수식·설명 카드", variable=self.cards).pack(side="left")
        self.math_engine = tk.StringVar(value=MATH_ENGINES[0])
        ttk.Combobox(options, textvariable=self.math_engine, values=MATH_ENGINES,
                     state="readonly", width=13).pack(side="right")
        ttk.Label(options, text="수학 렌더러").pack(side="right", padx=5)
        sources = ttk.Frame(form)
        sources.pack(fill="x", pady=(8, 0))
        ttk.Button(sources, text="초안 장면 편집", command=self.edit_scene_media).pack(side="left")
        self.use_pixabay = tk.BooleanVar(value=False)
        ttk.Checkbutton(sources, text="Pixabay 무료 자료 포함", variable=self.use_pixabay,
                        command=self.change_pixabay).pack(side="left", padx=(12, 6))
        self.pixabay_key = ttk.Entry(sources, width=19, show="*", state="disabled")
        self.pixabay_key.pack(side="left", fill="x", expand=True)
        voice = ttk.Frame(form)
        voice.pack(fill="x", pady=(8, 0))
        self.voice_button = ttk.Button(voice, text="내 목소리 파일 불러오기", command=self.choose_narration)
        self.voice_button.pack(side="left")
        ttk.Button(voice, text="연결 해제", command=self.clear_narration).pack(side="left", padx=5)
        self.include_voice = tk.BooleanVar(value=True)
        ttk.Checkbutton(voice, text="MP4에 음성 포함", variable=self.include_voice).pack(side="left")
        self.voice_label = ttk.Label(voice, text="선택 사항")
        self.voice_label.pack(side="left", padx=8)
        ttk.Button(voice, text="수학 검증", command=self.check_project_math).pack(side="right")
        self.status = ttk.Label(form, text="")
        self.status.pack(anchor="w", pady=(12, 0))
        self.restore_draft()
        self.refresh_format()
        self.script.edit_modified(False)
        self.script.bind("<<Modified>>", self.script_changed)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def restore_draft(self):
        try:
            saved = json.loads(self.draft.read_text(encoding="utf-8"))
            self.script.insert("1.0", saved["script"])
            self.top_title.insert(0, saved.get("title", ""))
            self.video_format.set(saved.get("video_format", SHORTS) if saved.get("video_format") in FORMAT_LIMITS else SHORTS)
            self.auto_seconds.set(bool(saved.get("auto_seconds", True)))
            if saved.get("math_engine") in MATH_ENGINES:
                self.math_engine.set(saved["math_engine"])
            self.seconds.set(saved["seconds"])
            self.overrides = {(row["scene"], row["query"], row["passage"]): tuple(row["paths"])
                              for row in saved.get("verified_scene_files", [])
                              if isinstance(row, dict) and {"scene", "query", "passage", "paths"} <= row.keys()
                              and isinstance(row["paths"], list) and 1 <= len(row["paths"]) <= 3
                              and all(isinstance(path, str) and Path(path).is_file() for path in row["paths"])}
            self.edits = {(row["scene"], row["query"], row["passage"]): row["values"]
                          for row in saved.get("scene_edits", [])
                          if isinstance(row, dict) and {"scene", "query", "passage", "values"} <= row.keys()
                          and isinstance(row["values"], dict)}
            raw_presets = saved.get("statistics_presets", {})
            if isinstance(raw_presets, dict):
                self.statistics_presets = {topic: {name: value for name, value in values.items()
                                                   if name in ("pace", "engine") and isinstance(value, str)}
                                           for topic, values in raw_presets.items() if isinstance(values, dict)}
            self.update_plan()
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save_draft(self):
        try:
            script, seconds = self.inputs()
            self.draft.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.draft.parent, mode="w", encoding="utf-8",
                                             delete=False) as file:
                pending = Path(file.name)
                scene_files = [{"scene": index, "query": query, "passage": passage, "paths": paths}
                               for (index, query, passage), paths in list(self.overrides.items())[-30:]]
                scene_edits = [{"scene": index, "query": query, "passage": passage, "values": values}
                               for (index, query, passage), values in list(self.edits.items())[-30:]]
                json.dump({"script": script, "seconds": seconds, "title": self.top_title.get().strip(),
                           "verified_scene_files": scene_files, "scene_edits": scene_edits,
                           "statistics_presets": self.statistics_presets,
                           "video_format": self.video_format.get(), "auto_seconds": self.auto_seconds.get(),
                           "math_engine": self.math_engine.get()},
                          file, ensure_ascii=False)
            try:
                os.replace(pending, self.draft)
            finally:
                pending.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass

    def close(self):
        if self.busy:
            messagebox.showinfo("처리 중", "현재 작업을 마친 뒤 앱을 닫아 주세요.", parent=self.root)
            return
        self.save_draft()
        if self.preview_folder:
            self.preview_folder.cleanup()
        self.root.destroy()

    def choose_narration(self):
        if self.busy:
            return
        try:
            script, _ = self.inputs()
        except ValueError as error:
            messagebox.showerror("내레이션", str(error), parent=self.root)
            return
        if not script:
            messagebox.showerror("내레이션", "먼저 내레이션과 같은 대본을 입력해 주세요.", parent=self.root)
            return
        path = filedialog.askopenfilename(filetypes=[("내레이션", "*.wav *.mp3 *.m4a *.aac *.flac *.ogg")])
        if not path:
            return
        self.busy = True
        self.voice_button.config(state="disabled")
        self.voice_label.config(text="PC에서 음성 분석 중")
        max_duration = FORMAT_LIMITS[self.video_format.get()]

        def completed(result, error):
            self.busy = False
            self.voice_button.config(state="normal")
            if error:
                self.voice_label.config(text=Path(self.narration[0]).name[:24] if self.narration else "선택 사항")
                messagebox.showerror("내레이션 분석", error, parent=self.root)
            else:
                words, duration = result
                self.narration = (Path(path), words, duration)
                self.voice_label.config(text=f"{Path(path).name[:20]} · {duration:.1f}초")
                self.format_changed()

        def worker():
            try:
                words, duration = transcribe_narration(path, APP_DATA, find_ffmpeg(),
                                                       "ko" if re.search(r"[가-힣]", script) else None,
                                                       max_duration=max_duration)
                align_script([script_lines(script)], words, duration, FPS)
            except Exception as error:
                self.root.after(0, completed, None, str(error))
            else:
                self.root.after(0, completed, (words, duration), None)

        threading.Thread(target=worker, daemon=True).start()

    def clear_narration(self):
        if not self.busy:
            self.narration = None
            self.voice_label.config(text="선택 사항")
            self.format_changed()

    def refresh_format(self):
        mode = self.video_format.get()
        limit = FORMAT_LIMITS[mode]
        self.length_box.config(to=limit, state="readonly" if self.auto_seconds.get() or self.narration else "normal")
        if self.auto_seconds.get() or self.narration:
            script = self.script.get("1.0", "end-1c")
            estimate = math.ceil(self.narration[2]) if self.narration else estimated_seconds(script)
            self.seconds.set(str(min(limit, estimate)))
        self.format_note.config(text="초 · 16:9" if mode == LONGFORM else "초 · 9:16")
        resolution = "1920 × 1080" if mode == LONGFORM else "1080 × 1920"
        self.status.config(text=f"{resolution} · 30 fps")
        if self.auto_seconds.get() and not self.narration and estimated_seconds(
                self.script.get("1.0", "end-1c")) > limit and mode == SHORTS:
            self.status.config(text="대본 분량이 숏츠 59초를 넘습니다. 길게 읽으려면 롱폼을 선택하세요.")

    def format_changed(self, _event=None):
        self.refresh_format()
        self.update_plan()

    def manual_length_changed(self, _event=None):
        if not self.auto_seconds.get() and not self.narration:
            try:
                script, seconds = self.inputs()
                if script and self.planned_length != seconds:
                    self.update_plan()
            except ValueError:
                pass

    def preview_cache(self):
        if self.preview_folder is None:
            APP_DATA.mkdir(parents=True, exist_ok=True)
            self.preview_folder = tempfile.TemporaryDirectory(prefix="shorts-preview-", dir=APP_DATA,
                                                               ignore_cleanup_errors=True)
        return Path(self.preview_folder.name)

    def script_changed(self, _event):
        if not self.script.edit_modified():
            return
        self.script.edit_modified(False)
        if self.pending_plan is not None:
            self.root.after_cancel(self.pending_plan)
        self.pending_plan = self.root.after(500, self.update_plan)

    def set_plan(self, text):
        self.plan.delete("1.0", "end")
        self.plan.insert("1.0", text)

    def update_plan(self):
        if self.pending_plan is not None:
            self.root.after_cancel(self.pending_plan)
            self.pending_plan = None
        self.refresh_format()
        try:
            script, seconds = self.inputs()
        except ValueError:
            return
        self.set_plan(automatic_plan(script, seconds, self.video_format.get()) if script else "")
        self.planned_length = seconds
        self.save_draft()
        if script and not (self.video_format.get() == SHORTS and self.auto_seconds.get() and not self.narration
                           and estimated_seconds(script) > FORMAT_LIMITS[SHORTS]):
            self.status.config(text="대본에서 장면 계획을 만들었습니다.")

    def plan_with_ollama(self):
        try:
            script, seconds = self.inputs()
            if not script:
                raise ValueError("대본을 먼저 입력해 주세요.")
        except ValueError as error:
            messagebox.showerror("입력 확인", str(error))
            return
        self.status.config(text="Ollama에서 장면 구성 중")

        def apply_plan(text):
            if self.script.get("1.0", "end-1c").strip() == script:
                self.set_plan(text)
                self.status.config(text="Ollama 장면 계획을 적용했습니다.")

        def worker():
            try:
                text = local_plan(script, seconds)
                read_plan(text, seconds)
            except (RuntimeError, ValueError) as error:
                self.root.after(0, messagebox.showerror, "Ollama 장면 구성", str(error))
            else:
                self.root.after(0, apply_plan, text)

        threading.Thread(target=worker, daemon=True).start()

    def inputs(self):
        script = self.script.get("1.0", "end-1c").strip()
        limit = FORMAT_LIMITS[self.video_format.get()]
        if self.narration:
            seconds = min(limit, math.ceil(self.narration[2]))
        elif self.auto_seconds.get():
            seconds = min(limit, estimated_seconds(script))
        else:
            try:
                seconds = int(self.seconds.get())
            except ValueError:
                seconds = 0
        if not 5 <= seconds <= limit:
            raise ValueError(f"영상 길이는 5~{limit}초로 입력해 주세요.")
        return script, seconds

    def copy_prompt(self):
        try:
            script, seconds = self.inputs()
            if not script:
                raise ValueError("대본을 먼저 입력해 주세요.")
        except ValueError as error:
            messagebox.showerror("입력 확인", str(error))
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(prompt_for(script, seconds))
        self.status.config(text="ChatGPT에 붙여 넣고 받은 JSON을 장면 JSON 칸에 넣어 주세요.")
        messagebox.showinfo(
            "ChatGPT 요청 복사 완료",
            "요청을 클립보드에 복사했습니다.\n\n"
            "1. ChatGPT 입력창에 Ctrl+V로 붙여 넣고 전송하세요.\n"
            "2. 응답으로 받은 JSON을 이 앱의 장면 JSON 칸에 붙여 넣으세요.",
            parent=self.root,
        )

    def choose_media(self):
        selected = filedialog.askopenfilenames(filetypes=[
            ("영상과 사진", MEDIA_PATTERNS),
            ("모든 파일", "*.*"),
        ])
        if selected and self.confirm_media_license(self.root):
            self.media = selected
            self.media_label.config(text=f"내 파일 모드 · {len(selected)}개 선택됨")

    def confirm_media_license(self, parent):
        return messagebox.askyesno(
            "자료 이용 조건 확인",
            "선택한 모든 사진과 영상이 CC0 또는 전 세계 퍼블릭 도메인에 해당하나요? "
            "원본의 이용 조건을 확인한 파일만 선택해 주세요.",
            parent=parent,
        )

    def clear_media(self):
        self.media = ()
        self.change_pixabay()

    def change_pixabay(self):
        enabled = self.use_pixabay.get()
        self.pixabay_key.config(state="normal" if enabled else "disabled")
        if not self.media:
            self.media_label.config(text=("Pixabay 이용 조건이 적용되는 자료도 검색합니다. 키를 입력하세요."
                                          if enabled else "CC0 · 퍼블릭 도메인 자료와 자체 설명 카드"))

    def edit_scene_media(self):
        if self.busy:
            return
        try:
            script, seconds = self.inputs()
            if self.media:
                raise ValueError("장면별 선택을 사용하려면 ‘내 영상·사진 선택’의 파일을 먼저 지워 주세요.")
            if self.pending_plan is not None:
                self.update_plan()
            raw = self.plan.get("1.0", "end-1c").strip()
            mode = self.video_format.get()
            _, notes, proof = repair_script(script, title=self.top_title.get().strip())
            if proof:
                scenes = structured_scene_layout(proof, seconds, script)
                passages, specs = proof
            else:
                scenes = read_plan(raw or automatic_plan(script, seconds, mode), seconds)
                passages, specs = scene_texts(script, len(scenes), mode), []
            aligned_voice = self.narration
            spoken_passages = planned_display_passages(script, proof, with_voice=bool(aligned_voice)) if proof else passages
        except ValueError as error:
            messagebox.showerror("장면별 자료", str(error), parent=self.root)
            return
        keys = [(index, query, passage) for index, ((query, _), passage) in enumerate(
            zip(scenes, passages)
        )]
        window = tk.Toplevel(self.root)
        window.title("초안 장면 편집·미리보기")
        window.transient(self.root)
        window.grab_set()
        window.geometry("770x650")
        body = ttk.Frame(window, padding=14)
        body.pack(fill="both", expand=True)
        choices = tk.Listbox(body, height=9, exportselection=False)
        choices.pack(fill="both", expand=True)
        detail = ttk.Label(body, wraplength=620, justify="left")
        detail.pack(fill="x", pady=10)
        fields = ttk.Frame(body)
        fields.pack(fill="x", pady=(0, 10))
        field_values = {}
        for row, (name, label) in enumerate((
            ("heading", "카드 제목"), ("concept", "화면 핵심·LaTeX 수식"),
            ("keyword", "효과를 맞출 대본 단어"), ("seconds", "장면 길이(초)"),
        )):
            ttk.Label(fields, text=label).grid(row=row, column=0, sticky="w", pady=3, padx=(0, 10))
            field_values[name] = ttk.Entry(fields)
            field_values[name].grid(row=row, column=1, sticky="ew", pady=3)
        fields.columnconfigure(1, weight=1)
        pace = tk.StringVar(window)
        renderer = tk.StringVar(window)
        renderer_choices = ("Manim 우선", "Matplotlib 우선")
        ttk.Label(fields, text="변화 속도").grid(row=4, column=0, sticky="w", pady=3)
        pace_picker = ttk.Combobox(fields, textvariable=pace, values=("", *PACE_OPTIONS), state="readonly")
        pace_picker.grid(row=4, column=1, sticky="ew", pady=3)
        ttk.Label(fields, text="그래프 렌더러").grid(row=5, column=0, sticky="w", pady=3)
        renderer_picker = ttk.Combobox(fields, textvariable=renderer, values=("", *renderer_choices), state="readonly")
        renderer_picker.grid(row=5, column=1, sticky="ew", pady=3)
        preview_status = ttk.Label(body, text="")
        preview_status.pack(fill="x", pady=(0, 6))

        def value(name, content, locked=False):
            entry = field_values[name]
            entry.config(state="normal")
            entry.delete(0, "end")
            entry.insert(0, str(content))
            if locked:
                entry.config(state="readonly")

        def timing_rows():
            return scene_timeline(scenes, spoken_passages, self.edits, aligned_voice, mode)

        def model_at(index):
            return specs[index] if specs else {"kind": "ordinary"}

        def update_detail(_event=None):
            selected = choices.curselection()
            if selected:
                index, query, passage = keys[selected[0]]
                paths = self.overrides.get(keys[selected[0]], ())
                names = " / ".join(Path(path).name for path in paths)
                current = self.edits.get(keys[selected[0]], {})
                model = model_at(index)
                topic = statistics_topic(model)
                shared = self.statistics_presets.get(topic, {})
                defaults = (" · 주제 기본값 " + " / ".join(shared.values())) if shared else ""
                detail.config(text=f"{index + 1}. {spoken_passages[index] or query}\n{names or '앱에서 자동 선택'}{defaults}")
                for name in ("heading", "concept", "keyword"):
                    value(name, current.get(name, ""), locked=model["kind"] != "ordinary" and name != "heading")
                pace.set(current.get("pace", ""))
                renderer.set(current.get("engine", ""))
                pace_picker.config(state="readonly" if topic else "disabled")
                renderer_picker.config(state="readonly" if model["kind"] == "statistics" else "disabled")
                try:
                    duration = timing_rows()[index]["frames"] / FPS
                except ValueError:
                    duration = scenes[index][1] / FPS
                value("seconds", f"{duration:.2f}" if aligned_voice else current.get("seconds", ""),
                      locked=bool(aligned_voice))
                preview_status.config(text=("길이는 음성 타이밍을 따릅니다." if aligned_voice
                                            else f"현재 장면 {duration:.2f}초 · 비워 두면 자동"))

        def refresh(index=0):
            choices.delete(0, "end")
            for key in keys:
                row, query, passage = key
                paths = self.overrides.get(key, ())
                current = self.edits.get(key, {})
                card = scene_card(passage, script, current) if self.cards.get() or current.get("concept") else None
                spec = scene_math(passage, current) if card else None
                if model_at(row)["kind"] != "ordinary":
                    label = model_at(row)["title"]
                elif len(paths) > 1:
                    label = f"{len(paths)}분할"
                elif paths:
                    label = Path(paths[0]).name
                elif spec:
                    label = VISUAL_NAMES.get(spec["kind"], spec["title"])
                elif card and len(card) == 3 and card[2] in {"compare", "steps"}:
                    label = f"{len(card[1])}분할 설명"
                else:
                    label = "설명 카드" if card else "자동 검색"
                choices.insert("end", f"{row + 1}. {current.get('heading') or (card[0] if card else '') or query} · {label}")
            choices.selection_set(index)
            choices.see(index)
            update_detail()

        def assign():
            selected = choices.curselection()
            if not selected:
                return
            if model_at(selected[0])["kind"] != "ordinary":
                messagebox.showinfo("장면별 자료", "자동 검증된 그래프와 도형을 사용하는 장면입니다.", parent=window)
                return
            files = filedialog.askopenfilenames(parent=window, filetypes=[("영상과 사진", MEDIA_PATTERNS)])
            if len(files) > 3:
                messagebox.showerror("장면별 자료", "한 장면에는 최대 세 파일을 선택할 수 있습니다.", parent=window)
                return
            if files and self.confirm_media_license(window):
                self.overrides[keys[selected[0]]] = files
                self.save_draft()
                refresh(selected[0])

        def clear():
            selected = choices.curselection()
            if selected:
                self.overrides.pop(keys[selected[0]], None)
                self.save_draft()
                refresh(selected[0])

        def apply_fields():
            selection = choices.curselection()
            if not selection:
                return False
            index = selection[0]
            key = keys[index]
            values = {name: entry.get().strip() for name, entry in field_values.items() if entry.get().strip()}
            previous = self.edits.get(key)
            model = model_at(index)
            if statistics_topic(model) and pace.get() in PACE_OPTIONS:
                values["pace"] = pace.get()
            if model["kind"] == "statistics" and renderer.get() in renderer_choices:
                values["engine"] = renderer.get()
            try:
                if len(values.get("heading", "")) > 26 or len(wrap_complete_sentence(values.get("concept", ""))) > 4:
                    raise ValueError("카드 제목은 26자 이내, 화면 핵심은 4줄 이내로 입력해 주세요.")
                keyword = spoken_characters(values.get("keyword", ""))
                if values.get("keyword") and (not keyword or keyword not in spoken_characters(key[2])):
                    raise ValueError("강조 효과를 맞출 단어는 해당 장면의 대본에서 골라 주세요.")
                if model["kind"] != "ordinary":
                    values.pop("concept", None)
                    values.pop("keyword", None)
                    validate_scene_heading(values.get("heading", ""), key[2])
                elif values.get("concept") or values.get("heading"):
                    validate_text(values.get("concept", "") + "\n" + values.get("heading", ""), context=script)
                    validate_visual(scene_math(key[2], values))
                if aligned_voice:
                    values.pop("seconds", None)
                    if previous and previous.get("seconds"):
                        values["seconds"] = previous["seconds"]
                elif "seconds" in values:
                    seconds_value = float(values["seconds"])
                    if not math.isfinite(seconds_value) or not 0.5 <= seconds_value <= FORMAT_LIMITS[mode]:
                        raise ValueError(f"한 장면 길이는 0.5~{FORMAT_LIMITS[mode]}초 사이로 입력해 주세요.")
                    values["seconds"] = seconds_value
                if values:
                    self.edits[key] = values
                else:
                    self.edits.pop(key, None)
                timing_rows()
            except ValueError as error:
                if previous is None:
                    self.edits.pop(key, None)
                else:
                    self.edits[key] = previous
                messagebox.showerror("장면 편집", str(error), parent=window)
                return False
            self.save_draft()
            refresh(index)
            return True

        def save_preset():
            selected = choices.curselection()
            if not selected:
                return
            model = model_at(selected[0])
            topic = statistics_topic(model)
            if not topic:
                preview_status.config(text="확률·통계 장면을 선택해 주세요.")
                return
            values = {}
            if pace.get() in PACE_OPTIONS:
                values["pace"] = pace.get()
            if model["kind"] == "statistics" and renderer.get() in renderer_choices:
                values["engine"] = renderer.get()
            if values:
                self.statistics_presets[topic] = values
            else:
                self.statistics_presets.pop(topic, None)
            self.save_draft()
            refresh(selected[0])
            preview_status.config(text="이 주제의 다음 대본에도 적용됩니다." if values else "주제 기본값을 초기화했습니다.")

        def preview():
            if self.busy or not apply_fields():
                return
            index = choices.curselection()[0]
            try:
                settings = self.render_options(script, scenes, ())
                folder = self.preview_cache()
            except (ValueError, OSError) as error:
                messagebox.showerror("미리보기", str(error), parent=window)
                return
            output = folder / f"scene-{index+1}-{uuid.uuid4().hex[:6]}.mp4"
            self.busy = True
            preview_status.config(text="선택한 장면을 만드는 중")

            def done(error):
                self.busy = False
                if window.winfo_exists():
                    preview_status.config(text="미리보기 완료" if not error else "미리보기 실패")
                if error:
                    messagebox.showerror("미리보기", error, parent=self.root)
                else:
                    try:
                        os.startfile(str(output))
                    except OSError:
                        messagebox.showinfo("미리보기 저장", str(output), parent=self.root)

            def worker():
                try:
                    render(output, scenes, (), seconds, lambda _: None, **settings,
                           preview_index=index, structured_preview=bool(proof),
                           asset_cache=self.asset_cache, cache_dir=folder)
                except Exception as error:
                    self.root.after(0, done, str(error))
                else:
                    self.root.after(0, done, None)

            threading.Thread(target=worker, daemon=True).start()

        def copy_geogebra():
            if self.busy:
                return
            selected = choices.curselection()
            if not selected:
                return
            _, _, passage = keys[selected[0]]
            edit = {"concept": field_values["concept"].get().strip()}
            try:
                validate_text(script)
                if edit["concept"]:
                    validate_text(passage + "\n" + edit["concept"], context=script)
                spec = scene_math(passage, edit)
                if not spec or spec["kind"] not in {"curve", "geometry"}:
                    raise ValueError("함수 그래프 또는 기하 도형 장면을 선택해 주세요.")
                original = scene_math(passage, {})
                if edit["concept"] and original and original["kind"] == spec["kind"]:
                    if spec["kind"] == "curve":
                        verify_same_graph(original, spec)
                    else:
                        verify_same_geometry(original, spec)
                commands = geogebra_commands(spec)
            except ValueError as error:
                messagebox.showerror("GeoGebra 명령", str(error), parent=window)
                return
            window.clipboard_clear()
            window.clipboard_append("\n".join(commands))
            messagebox.showinfo("GeoGebra 명령 복사 완료",
                                "검증된 명령을 복사했습니다. GeoGebra 입력창에서 한 줄씩 실행할 수 있습니다.",
                                parent=window)

        ttk.Button(fields, text="GeoGebra 명령 복사", command=copy_geogebra).grid(
            row=6, column=1, sticky="w", pady=(5, 0))
        controls = ttk.Frame(body)
        controls.pack(fill="x")
        ttk.Button(controls, text="사진·영상 1~3개 지정", command=assign).pack(side="left")
        ttk.Button(controls, text="자동 선택으로", command=clear).pack(side="left", padx=6)
        ttk.Button(controls, text="변경 적용", command=apply_fields).pack(side="left")
        ttk.Button(controls, text="장면 재생성", command=preview).pack(side="left", padx=6)
        ttk.Button(controls, text="주제 기본값 저장", command=save_preset).pack(side="left")
        ttk.Button(controls, text="완료", command=window.destroy).pack(side="right")
        choices.bind("<<ListboxSelect>>", update_detail)
        refresh()

    def render_options(self, script, scenes, media):
        pixabay_key = self.pixabay_key.get().strip() if self.use_pixabay.get() and not media else ""
        if self.use_pixabay.get() and not media and (not pixabay_key or any(
                char.isspace() for char in pixabay_key) or "://" in pixabay_key or "key=" in pixabay_key):
            raise ValueError("Pixabay API 키 값만 입력해 주세요.")
        if pixabay_key and not (len(scenes) > 1 or (self.captions.get() and script)):
            raise ValueError("Pixabay 자료는 편집한 영상에 사용해 주세요. 대본 자막이나 다른 장면을 추가하세요.")
        return {"script": script, "motion": self.motion.get(), "captions": self.captions.get(),
                "cards": self.cards.get(), "overrides": dict(self.overrides), "pixabay_key": pixabay_key,
                "title": self.top_title.get().strip(), "edits": dict(self.edits),
                "narration": self.narration, "include_voice": self.include_voice.get(),
                "video_format": self.video_format.get(), "math_engine": self.math_engine.get(),
                "presets": dict(self.statistics_presets)}

    def check_project_math(self):
        if self.busy:
            return
        try:
            script, seconds = self.inputs()
            if self.pending_plan is not None:
                self.update_plan()
            mode = self.video_format.get()
            raw = self.plan.get("1.0", "end-1c").strip()
            media = tuple(self.media)
            scenes = [("", 1) for _ in media] if media else read_plan(raw or automatic_plan(script, seconds, mode), seconds)
            passages = scene_texts(script, len(scenes), mode)
            edits, overrides = dict(self.edits), dict(self.overrides)
            title = video_headline(script, self.top_title.get())
            cards = self.cards.get()
        except ValueError as error:
            messagebox.showerror("수학 검증", str(error), parent=self.root)
            return
        self.busy = True
        self.status.config(text="수학 검증 중")

        def done(ok, text):
            self.busy = False
            self.status.config(text="수학 검증 통과" if ok else "수학 검증 실패")
            dialog = messagebox.showinfo if ok else messagebox.showerror
            dialog("수학 검증", text, parent=self.root)

        def worker():
            status = []
            try:
                verify_project(script, scenes, passages, edits, media, overrides, title, cards, status.append)
            except MathVerificationError:
                _, notes, _ = repair_script(script, title=title)
                self.root.after(0, done, True, "\n".join(notes) or "검증이 어려운 장면 요소는 제작 시 기본 설명으로 교체됩니다.")
            except Exception as error:
                self.root.after(0, done, False, str(error))
            else:
                self.root.after(0, done, True, status[-1])

        threading.Thread(target=worker, daemon=True).start()

    def start(self):
        if self.busy:
            return
        try:
            script, seconds = self.inputs()
            if self.pending_plan is not None:
                self.update_plan()
            media = self.media
            raw = self.plan.get("1.0", "end-1c").strip()
            if not media and not (script or raw):
                raise ValueError("대본 또는 장면 계획을 입력해 주세요.")
            if len(media) > seconds * 2:
                raise ValueError("선택한 파일 수를 줄이거나 영상 길이를 늘려 주세요.")
            mode = self.video_format.get()
            scenes = [] if media else read_plan(raw or automatic_plan(script, seconds, mode), seconds)
            settings = self.render_options(script, scenes, media)
            self.save_draft()
        except ValueError as error:
            messagebox.showerror("입력 확인", str(error))
            return
        path = filedialog.asksaveasfilename(defaultextension=".mp4", initialfile="shorts.mp4",
                                            initialdir=str(Path(__file__).resolve().parent),
                                            filetypes=[("MP4 영상", "*.mp4")])
        if not path:
            return
        self.go.config(state="disabled")
        self.busy = True
        folder = Path(self.preview_folder.name) if self.preview_folder else None

        def report(text):
            self.root.after(0, self.status.config, {"text": text})

        def worker():
            try:
                render(Path(path), scenes, media, seconds, report, **settings,
                       asset_cache=self.asset_cache, cache_dir=folder)
            except Exception as error:
                report("제작 중 오류가 발생했습니다.")
                self.root.after(0, messagebox.showerror, "제작 오류", str(error))
            else:
                report("MP4 저장 완료")
                self.root.after(0, messagebox.showinfo, "제작 완료", path)
            finally:
                self.root.after(0, finished)

        def finished():
            self.busy = False
            self.go.config(state="normal")
        threading.Thread(target=worker, daemon=True).start()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
