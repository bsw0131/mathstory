import json
from contextlib import closing
from html import unescape
from http.client import IncompleteRead
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
import uuid


FPS = 30
MAX_CLIP_BYTES = 180 * 1024 * 1024
MEDIA_PATTERNS = "*.mp4 *.mov *.mkv *.webm *.jpg *.jpeg *.png *.webp"
STILL_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
WIKIMEDIA_AGENT = "ShortsMaker/1.0 (https://github.com/bsw0131/movie)"
WIKIMEDIA_MEDIA_HOSTS = {"upload.wikimedia.org", "thumb.wikimedia.org"}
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
    (("산", "숲", "나무"), "forest landscape"),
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
    return f"{PLAN_INSTRUCTIONS}\nTotal: {seconds} seconds.\nScript:\n{script}"


def script_lines(script):
    return [line.strip() for line in re.split(r"\n+|(?<=[.!?。])\s+", script)
            if line.strip() and not re.fullmatch(r"(?:유튜브\s*)?쇼츠\s*대본(?:\s*[|｜].*)?", line.strip())]


def scene_texts(script, count):
    lines = script_lines(script)
    if not lines:
        return [""] * count
    if len(lines) < count:
        words = " ".join(lines).split()
        if len(words) >= count:
            lines = words
    return [" ".join(lines[index * len(lines) // count:(index + 1) * len(lines) // count])
            for index in range(count)]


def automatic_plan(script, seconds):
    lines = script_lines(script)
    if not lines:
        raise ValueError("대본을 먼저 입력해 주세요.")
    count = min(len(lines), max(1, min(10, round(seconds / 7))))
    scenes = []
    seen = set()
    for passage in scene_texts(script, count):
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
        scenes.append({"query": query, "seconds": max(1, len(passage))})
    timed = read_plan(json.dumps({"scenes": scenes}), seconds)
    return json.dumps({"scenes": [{"query": query, "seconds": round(frames / FPS, 3)}
                                   for query, frames in timed]}, indent=2, ensure_ascii=False)


EMPHASIS = re.compile(r"RSA|소인수분해|비밀번호|공개키|비밀키|개인정보|소수|보안|\d+(?:\.\d+)?(?:초|분|%|배|개)?",
                      flags=re.IGNORECASE)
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


def readable_caption_lines(text):
    lines = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}" if line else word
        if caption_width(candidate) <= CAPTION_MAX_WIDTH:
            line = candidate
            continue
        if line:
            lines.append(line)
        line = ""
        for char in word:
            if caption_width(line + char) > CAPTION_MAX_WIDTH:
                lines.append(line)
                line = ""
            line += char
    if line:
        lines.append(line)
    return lines


def write_subtitles(path, passage, frames):
    cues = []
    for sentence in script_lines(passage):
        lines = readable_caption_lines(sentence)
        cues.extend(lines[index:index + 2] for index in range(0, len(lines), 2))
    weights = [sum(caption_width(line) for line in cue) for cue in cues]
    total = sum(weights)
    minimum = min(round(1.15 * FPS), frames // max(1, len(cues)))
    variable = frames - minimum * len(cues)
    events = []
    start = 0
    for index, cue in enumerate(cues):
        end = minimum * (index + 1) + round(variable * sum(weights[:index + 1]) / max(1, total))
        if end > start:
            timing = f"{subtitle_time(start)},{subtitle_time(end)},Caption,,0,0,0,,"
            half_width = round(max(caption_width(line) for line in cue) / 2) + 22
            half_height = round((len(cue) - 1) * CAPTION_LINE_HEIGHT / 2) + 57
            left, right = 540 - half_width, 540 + half_width
            top, bottom = CAPTION_CENTER - half_height, CAPTION_CENTER + half_height
            box = f"m {left} {top} l {right} {top} {right} {bottom} {left} {bottom}"
            events.append(f"Dialogue: 0,{timing}" +
                          r"{\an7\pos(0,0)\p1\bord0\shad0\c&H000000&}" + box)
            for row, line in enumerate(cue):
                y = CAPTION_CENTER + round((row - (len(cue) - 1) / 2) * CAPTION_LINE_HEIGHT)
                tags = fr"{{\an5\pos(540,{y})\fs{CAPTION_FONT_SIZE}\bord0\shad0\c&HFFFFFF&}}"
                events.append(f"Dialogue: 1,{timing}" + tags + ass_text(line))
        start = end
    path.write_text(SUBTITLE_STYLES + "\n".join(events) + "\n", encoding="utf-8")


def explanation_card(text):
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
        return "RSA의 키 역할", ["공개키  →  암호화", "비밀키  →  복호화"]
    if "소인수분해" in text and re.search(r"곱|어렵|rsa", text, re.IGNORECASE):
        return "RSA의 수학적 원리", ["소수 두 개 → 곱하기", "곱 → 두 소수 찾기"]
    if "소수" in text and "자기 자신" in text and "나누" in text:
        return "소수란?", ["약수가 1과 자기 자신", "두 개뿐인 자연수"]
    definition = re.search(r"(?:^|[.!?]\s+)([가-힣A-Za-z][가-힣A-Za-z0-9 ·-]{0,14})란\s+([^.!?。]+)", text)
    if definition:
        title, body = definition.groups()
        if len(body) <= 50:
            return title.strip() + "란?", caption_lines(body, 16)
    return None


def write_card(path, card, frames, motion):
    title, lines = card
    end = subtitle_time(frames)
    intro = r"\fad(150,120)" if motion else ""
    border = r"{\an7\pos(0,0)\p1\bord0\shad0\c&HE8DF80&" + intro + "}"
    fill = r"{\an7\pos(0,0)\p1\bord0\shad0\c&H4A2E16&" + intro + "}"
    box = ("m 116 594 l 928 594 b 950 594 968 612 968 634 l 968 1130 "
           "b 968 1152 950 1170 928 1170 l 116 1170 b 94 1170 76 1152 76 1130 "
           "l 76 634 b 76 612 94 594 116 594")
    inner = ("m 116 598 l 928 598 b 948 598 964 614 964 634 l 964 1130 "
             "b 964 1150 948 1166 928 1166 l 116 1166 b 96 1166 80 1150 80 1130 "
             "l 80 634 b 80 614 96 598 116 598")
    events = [(0, border + box), (1, fill + inner)]
    elements = [(705, 54, title, "E8DF80")]
    for index, line in enumerate(lines):
        units = sum(0.52 if char.isascii() else 1 for char in line)
        font = min(132 if len(lines) == 1 else 76, int(780 / max(1, units)))
        elements.append((920 + round((index - (len(lines) - 1) / 2) * 105), font, line, "FFFFFF"))
    for y, font, text, color in elements:
        tags = fr"{{\an5\pos(522,{y})\fs{font}\bord0\shad0\c&H{color}&{intro}}}"
        events.append((2, tags + ass_text(text)))
    path.write_text(SUBTITLE_STYLES + "\n".join(
        f"Dialogue: {layer},0:00:00.00,{end},Caption,,0,0,0,,{event}"
        for layer, event in events
    ) + "\n", encoding="utf-8")


def scene_filters(passage, frames, index, count, motion, captions, still=False, card=False):
    filters = ["scale=1080:1920:force_original_aspect_ratio=increase:force_divisible_by=2",
               "crop=1080:1920", "setsar=1", "fps=30"]
    question = "?" in passage or "？" in passage
    numerical = bool(re.search(r"\d", passage))
    progress = f"min(on/{max(1, frames - 1)},1)"
    if card:
        filters.extend(["drawgrid=w=90:h=90:t=2:c=white@0.08", f"ass=card-{index:02d}.ass"])
    elif motion:
        if question:
            zoom = "1+0.09*min(on/10,1)"
            x = "(iw-iw/zoom)/2"
        elif numerical or EMPHASIS.search(passage):
            zoom = f"1+0.10*{progress}"
            x = "(iw-iw/zoom)/2"
        else:
            zoom = "1.07"
            x = f"(iw-iw/zoom)*{progress}" if index % 2 == 0 else f"(iw-iw/zoom)*(1-{progress})"
        filters.append(f"zoompan=z='{zoom}':x='{x}':y='(ih-ih/zoom)/2':d=1:s=1080x1920:fps=30")
        if re.search(r"암호|보안|디지털|서버|RSA", passage, re.IGNORECASE):
            filters.append("eq=contrast=1.08:saturation=0.88")
        elif numerical:
            filters.append("eq=contrast=1.06:saturation=1.10")
        fade = min(6, frames // 5)
        if fade:
            color = "white" if index and numerical else "black"
            filters.append(f"fade=t=in:s=0:n={fade}:color={color}")
            if index < count - 1 or still:
                filters.append(f"fade=t=out:s={frames-fade}:n={fade}")
    if captions and passage:
        filters.append(f"ass=caption-{index:02d}.ass")
    filters.extend(["setsar=1", "format=yuv420p"])
    return ",".join(filters)


def read_plan(raw, seconds):
    raw = raw.strip()
    if raw.startswith("```") and raw.endswith("```"):
        raw = raw.split("\n", 1)[-1][:-3].strip()
    try:
        scenes = json.loads(raw)["scenes"]
        if not isinstance(scenes, list) or not 1 <= len(scenes) <= 10:
            raise ValueError
        queries = [scene["query"].strip() for scene in scenes]
        weights = [float(scene["seconds"]) for scene in scenes]
        if not all(1 <= len(query) <= 100 for query in queries):
            raise ValueError
        if not all(0 < weight <= 120 for weight in weights):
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


def pexels_candidates(query, key, frames):
    params = urlencode({"query": query, "orientation": "portrait", "per_page": 12})
    request = Request(f"https://api.pexels.com/v1/videos/search?{params}",
                      headers={"Authorization": key})
    try:
        videos = get_json(request)["videos"]
    except HTTPError as error:
        messages = {401: "Pexels API 키를 확인해 주세요.",
                    403: "Pexels에서 이 API 키의 접근을 허용하지 않았습니다.",
                    429: "Pexels 검색 한도에 도달했습니다. 잠시 후 다시 시도해 주세요."}
        raise RuntimeError(messages.get(error.code, f"Pexels 검색 오류 ({error.code})")) from None
    for video in sorted(videos, key=lambda item: item["duration"] < frames / FPS):
        files = [file for file in video["video_files"]
                 if file.get("file_type") == "video/mp4" and file.get("width")
                 and file.get("height") and file["height"] > file["width"]
                 and urlsplit(file.get("link", "")).scheme == "https"]
        if files:
            best = min(files, key=lambda file: (
                file["width"] < 720, abs(file["width"] - 1080)))
            yield video, best["link"]


def pixabay_hits(query, key, *, check_connection=False, photos=False):
    if not key or any(char.isspace() for char in key) or "://" in key or "key=" in key:
        raise ValueError("Pixabay API 키 값만 붙여 넣어 주세요.")
    cache_dir = APP_DATA
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_key = f"photo:{query}" if photos else query
    with closing(sqlite3.connect(cache_dir / "pixabay.sqlite3")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS searches (query TEXT PRIMARY KEY, "
                   "expires REAL, hits TEXT)")
        cached = db.execute("SELECT hits FROM searches WHERE query=? AND expires>?",
                            (cache_key, time.time())).fetchone()
        if cached and not check_connection:
            return json.loads(cached[0])
        lang = "ko" if re.search(r"[가-힣]", query) else "en"
        parameters = {"key": key, "q": query, "lang": lang, "safesearch": "true", "per_page": 20}
        if photos:
            parameters["image_type"] = "photo"
        params = urlencode(parameters)
        endpoint = "https://pixabay.com/api/" if photos else "https://pixabay.com/api/videos/"
        try:
            request = Request(f"{endpoint}?{params}", headers={
                "Accept": "application/json", "User-Agent": "ShortsMaker/1.0",
            })
            hits = get_json(request)["hits"]
        except HTTPError as error:
            with error:
                body = error.read(4096).decode("utf-8", errors="replace").lower()
            if error.code == 429:
                reason = "검색 한도에 도달했습니다. 잠시 후 다시 시도해 주세요."
            elif error.headers.get("cf-mitigated") == "challenge":
                reason = "Pixabay의 웹 보안 확인이 앱의 요청을 차단했습니다."
            elif "invalid api key" in body or "invalid or missing api key" in body or error.code == 401:
                reason = "API 키 인증에 실패했습니다. Pixabay에 로그인해 표시된 키를 다시 복사해 주세요."
            elif error.code == 403:
                reason = "서버가 앱의 접근을 거부했습니다. 키가 틀렸는지는 이 응답만으로 확인할 수 없습니다."
            elif error.code == 400:
                reason = "서버가 검색 요청을 거부했습니다. 연결 확인으로 키와 검색 문제를 구분해 주세요."
            else:
                reason = "검색 요청을 처리하지 못했습니다."
            raise RuntimeError(f"Pixabay HTTP {error.code}\n{reason}") from None
        except (ValueError, KeyError, TypeError):
            raise RuntimeError("Pixabay에서 예상한 검색 응답을 받지 못했습니다.") from None
        except (URLError, TimeoutError):
            raise RuntimeError("Pixabay에 접속할 수 없습니다. 인터넷 연결을 확인해 주세요.") from None
        db.execute("DELETE FROM searches WHERE expires<=?", (time.time(),))
        db.execute("INSERT OR REPLACE INTO searches VALUES (?, ?, ?)",
                   (cache_key, time.time() + 86400, json.dumps(hits)))
        return hits


def pixabay_candidates(query, key, frames):
    candidates = []
    for hit in pixabay_hits(query, key):
        files = [file for file in hit["videos"].values()
                 if file.get("width") and file.get("height") and file.get("url")
                 and urlsplit(file["url"]).scheme == "https"
                 and urlsplit(file["url"]).hostname == "cdn.pixabay.com"
                 and (file.get("size") or 0) <= MAX_CLIP_BYTES]
        if files:
            def rank(file):
                width, height = file["width"], file["height"]
                crop_width = min(width, height * 9 / 16)
                return (width >= height, crop_width < 720, abs(crop_width - 1080))

            ordered = sorted(files, key=rank)
            best = ordered[0]
            video = {"id": hit["id"], "url": hit["pageURL"],
                     "user": {"name": hit["user"]},
                     "alternate_urls": list(dict.fromkeys(file["url"] for file in ordered[1:]))}
            candidates.append((best["width"] >= best["height"],
                               hit["duration"] < frames / FPS, video, best["url"]))
    candidates.sort(key=lambda item: item[:2])
    return [(video, url) for _, _, video, url in candidates]


def pixabay_photos(query, key):
    hits = sorted(pixabay_hits(query, key, photos=True),
                  key=lambda hit: hit.get("imageWidth", 0) > hit.get("imageHeight", 0))
    for hit in hits:
        urls = [url for field in ("largeImageURL", "webformatURL") if (url := hit.get(field))
                and urlsplit(url).scheme == "https"
                and urlsplit(url).hostname in {"pixabay.com", "cdn.pixabay.com"}]
        if urls:
            yield {"id": f"photo-{hit['id']}", "url": hit["pageURL"],
                   "user": {"name": hit["user"]}, "alternate_urls": urls[1:]}, urls[0]


def commons_photos(query):
    search = (f"{query} filetype:bitmap "
              "incategory:CC-BY-4.0|CC-BY-3.0|CC-BY-2.0|CC-Zero|PD-old|PD-US")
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
        info = next(iter(page.get("imageinfo", [])), {})
        if info.get("mime") not in {"image/jpeg", "image/png", "image/webp"}:
            continue
        meta = info.get("extmetadata", {})
        license_id = meta.get("License", {}).get("value", "").lower()
        label = meta.get("LicenseShortName", {}).get("value", "").strip()
        license_url = meta.get("LicenseUrl", {}).get("value", "")
        author_html = (meta.get("Attribution", {}).get("value")
                       or meta.get("Artist", {}).get("value", ""))
        author = " ".join(unescape(re.sub(r"<[^>]+>", " ", author_html)).split())
        cc_by = bool(re.fullmatch(r"cc-by-\d\.\d", license_id))
        if meta.get("Restrictions", {}).get("value", "").strip():
            continue
        if not (cc_by or license_id in {"pd", "cc0", "cc-zero", "pdm"}):
            continue
        if not label or (cc_by and (not author or urlsplit(license_url).hostname != "creativecommons.org")):
            continue
        link = info.get("thumburl") or info.get("url", "")
        link_parts = urlsplit(link)
        if link_parts.scheme != "https" or link_parts.hostname not in WIKIMEDIA_MEDIA_HOSTS:
            continue
        page_url = info.get("descriptionurl", "")
        if urlsplit(page_url).hostname != "commons.wikimedia.org":
            continue
        item = {"id": f"commons-{page['pageid']}", "url": page_url,
                "title": page["title"].removeprefix("File:"),
                "user": {"name": author}, "license": label, "license_url": license_url,
                "provider": "Wikimedia Commons"}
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
                                    "Accept": ("image/*" if photo else "video/mp4")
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


def download_stock(choices, path, provider, query):
    errors = []
    for video, url in choices[:5]:
        for variant in dict.fromkeys([url, *video.get("alternate_urls", [])[:2]]):
            try:
                download(variant, path)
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
        raise RuntimeError(f"영상 처리 오류\n{result.stderr[-1500:]}")


def render(output, key, scenes, media, seconds, report, provider="Pixabay", *,
           script="", motion=False, captions=False, cards=False, overrides=None,
           commons_fallback=False):
    executable = find_ffmpeg()
    output = output.resolve()
    temp_output = output.with_name(f".shorts-{uuid.uuid4().hex}.mp4")
    sources = []
    used = set()
    if media:
        count = min(len(media), seconds * 2)
        scenes = [("", ((index + 1) * seconds * FPS // count)
                   - (index * seconds * FPS // count)) for index in range(count)]
    passages = scene_texts(script, len(scenes))
    overrides = overrides or {}
    try:
        workspace = tempfile.TemporaryDirectory(prefix=".shorts-work-", dir=output.parent)
    except PermissionError:
        raise RuntimeError("선택한 저장 폴더에 작업 파일을 만들 수 없습니다.") from None
    with workspace as temp:
        work = Path(temp)
        try:
            temp_output.touch(exist_ok=False)
            concat = []
            for index, ((query, frames), passage) in enumerate(zip(scenes, passages)):
                report(f"장면 {index + 1}/{len(scenes)} 처리 중" + (f" · {query}" if query else ""))
                fixed_source = overrides.get((index, query, passage))
                card = explanation_card(passage) if cards and not media and not fixed_source else None
                if fixed_source:
                    source = Path(fixed_source).resolve()
                elif card:
                    report(f"장면 {index + 1}/{len(scenes)} · 설명 카드")
                    write_card(work / f"card-{index:02d}.ass", card, frames, motion)
                    source = "color=c=0x0B1529:s=1080x1920:r=30"
                elif media:
                    source = Path(media[index]).resolve()
                else:
                    choices = []
                    if provider != "Wikimedia Commons":
                        search = pixabay_candidates if provider == "Pixabay" else pexels_candidates
                        choices = list(search(query, key, frames))
                    if choices:
                        choices.sort(key=lambda item: item[0]["id"] in used)
                        source = work / "source.mp4"
                        video = download_stock(choices, source, provider, query)
                    else:
                        if provider == "Pixabay":
                            choices = list(pixabay_photos(query, key))
                        if not choices and (provider == "Wikimedia Commons" or commons_fallback):
                            choices = commons_photos(query)
                        if not choices:
                            raise RuntimeError(f"‘{query}’ 영상과 사진이 없습니다. 장면 검색어를 바꿔 주세요.")
                        choices.sort(key=lambda item: item[0]["id"] in used)
                        source = work / "source.jpg"
                        video = download_stock(choices, source, choices[0][0].get("provider", provider), query)
                    used.add(video["id"])
                    sources.append(" | ".join(part for part in (
                        video.get("provider", provider), video.get("title", query),
                        video.get("user", {}).get("name"), video.get("url"),
                        video.get("license"), video.get("license_url"),
                        "Adapted for a vertical video" if video.get("license") else None,
                    ) if part))
                still = not card and source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                if card:
                    input_args = ["-f", "lavfi"]
                elif still:
                    input_args = ["-loop", "1", "-framerate", str(FPS)]
                else:
                    input_args = ["-stream_loop", "-1"]
                segment = f"scene-{index:02d}.mp4"
                if captions and passage:
                    write_subtitles(work / f"caption-{index:02d}.ass", passage, frames)
                ffmpeg(executable, [
                    *input_args, "-i", str(source), "-map", "0:v:0", "-an",
                    "-vf", scene_filters(passage, frames, index, len(scenes), motion, captions, still, bool(card)),
                    "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "22",
                ], work, output=work / segment)
                concat.append(f"file '{segment}'")
            (work / "join.txt").write_text("\n".join(concat) + "\n", encoding="utf-8")
            report("MP4 저장 중")
            ffmpeg(executable, ["-f", "concat", "-safe", "1", "-i", str(work / "join.txt"),
                                "-c", "copy"], work, output=temp_output)
            os.replace(temp_output, output)
            if sources:
                credit = output.with_suffix(".sources.txt")
                credit.write_text("Media sources\n\n" + "\n".join(sources) + "\n", encoding="utf-8")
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
        self.pending_plan = None
        self.draft = APP_DATA / "draft.json"
        root.title("쇼츠 영상 만들기")
        root.geometry("740x720")
        root.minsize(610, 590)
        form = ttk.Frame(root, padding=20)
        form.pack(fill="both", expand=True)
        ttk.Label(form, text="한국어 대본").pack(anchor="w")
        self.script = tk.Text(form, height=8, wrap="word", undo=True)
        self.script.pack(fill="both", expand=True, pady=(4, 12))
        settings = ttk.Frame(form)
        settings.pack(fill="x")
        ttk.Label(settings, text="영상 길이(초)").pack(side="left")
        self.seconds = tk.StringVar(value="45")
        ttk.Spinbox(settings, from_=5, to=59, width=5, textvariable=self.seconds).pack(side="left", padx=8)
        self.provider = tk.StringVar(value="Pixabay")
        source = ttk.Combobox(settings, state="readonly", width=19,
                              textvariable=self.provider, values=("Pixabay", "Pexels", "Wikimedia Commons"))
        source.pack(side="left")
        source.bind("<<ComboboxSelected>>", self.source_changed)
        ttk.Label(settings, text="API 키").pack(side="left", padx=(10, 4))
        self.key = ttk.Entry(settings, show="*")
        self.key.pack(side="left", fill="x", expand=True)
        self.check = ttk.Button(settings, text="연결 확인", command=self.check_connection)
        self.check.pack(side="left", padx=(8, 0))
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
        self.media_label = ttk.Label(form, text="Pixabay 영상 검색 모드")
        self.media_label.pack(anchor="w", pady=(6, 0))
        options = ttk.Frame(form)
        options.pack(fill="x", pady=(8, 0))
        self.motion = tk.BooleanVar(value=True)
        self.captions = tk.BooleanVar(value=True)
        self.cards = tk.BooleanVar(value=True)
        self.commons_fallback = tk.BooleanVar(value=True)
        ttk.Checkbutton(options, text="장면 효과·전환", variable=self.motion).pack(side="left")
        ttk.Checkbutton(options, text="대본 자막", variable=self.captions).pack(side="left", padx=12)
        ttk.Checkbutton(options, text="수식·설명 카드", variable=self.cards).pack(side="left")
        sources = ttk.Frame(form)
        sources.pack(fill="x", pady=(8, 0))
        ttk.Button(sources, text="장면별 자료 선택", command=self.edit_scene_media).pack(side="left")
        ttk.Checkbutton(sources, text="자료가 없으면 위키미디어 사진 검색",
                        variable=self.commons_fallback).pack(side="left", padx=12)
        self.status = ttk.Label(form, text="1080 × 1920 · 30 fps · 무음")
        self.status.pack(anchor="w", pady=(12, 0))
        self.restore_draft()
        self.script.edit_modified(False)
        self.script.bind("<<Modified>>", self.script_changed)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def restore_draft(self):
        try:
            saved = json.loads(self.draft.read_text(encoding="utf-8"))
            self.script.insert("1.0", saved["script"])
            self.seconds.set(saved["seconds"])
            self.overrides = {(row["scene"], row["query"], row["passage"]): row["path"]
                              for row in saved.get("scene_files", [])
                              if isinstance(row, dict) and {"scene", "query", "passage", "path"} <= row.keys()
                              and isinstance(row["path"], str) and Path(row["path"]).is_file()}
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
                scene_files = [{"scene": index, "query": query, "passage": passage, "path": path}
                               for (index, query, passage), path in list(self.overrides.items())[-30:]]
                json.dump({"script": script, "seconds": seconds, "scene_files": scene_files},
                          file, ensure_ascii=False)
            try:
                os.replace(pending, self.draft)
            finally:
                pending.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass

    def close(self):
        self.save_draft()
        self.root.destroy()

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
        try:
            script, seconds = self.inputs()
        except ValueError:
            return
        self.set_plan(automatic_plan(script, seconds) if script else "")
        self.save_draft()
        if script:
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
        try:
            seconds = int(self.seconds.get())
        except ValueError:
            seconds = 0
        if not 5 <= seconds <= 59:
            raise ValueError("영상 길이는 5~59초로 입력해 주세요.")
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
        if selected:
            self.media = selected
            self.media_label.config(text=f"내 파일 모드 · {len(selected)}개 선택됨")

    def clear_media(self):
        self.media = ()
        self.media_label.config(text=f"{self.provider.get()} 영상 검색 모드")

    def source_changed(self, _event):
        self.key.delete(0, "end")
        if not self.media:
            self.clear_media()

    def edit_scene_media(self):
        try:
            script, seconds = self.inputs()
            if self.media:
                raise ValueError("장면별 선택을 사용하려면 ‘내 영상·사진 선택’의 파일을 먼저 지워 주세요.")
            if self.pending_plan is not None:
                self.update_plan()
            raw = self.plan.get("1.0", "end-1c").strip()
            scenes = read_plan(raw or automatic_plan(script, seconds), seconds)
        except ValueError as error:
            messagebox.showerror("장면별 자료", str(error), parent=self.root)
            return
        keys = [(index, query, passage) for index, ((query, _), passage) in enumerate(
            zip(scenes, scene_texts(script, len(scenes)))
        )]
        window = tk.Toplevel(self.root)
        window.title("장면별 영상·사진")
        window.transient(self.root)
        window.grab_set()
        window.geometry("680x455")
        body = ttk.Frame(window, padding=14)
        body.pack(fill="both", expand=True)
        choices = tk.Listbox(body, height=9, exportselection=False)
        choices.pack(fill="both", expand=True)
        detail = ttk.Label(body, wraplength=620, justify="left")
        detail.pack(fill="x", pady=10)

        def update_detail(_event=None):
            selected = choices.curselection()
            if selected:
                index, query, passage = keys[selected[0]]
                path = self.overrides.get(keys[selected[0]])
                detail.config(text=f"{index + 1}. {passage or query}\n{path or '앱에서 자동 선택'}")

        def refresh(index=0):
            choices.delete(0, "end")
            for key in keys:
                row, query, passage = key
                path = self.overrides.get(key)
                label = Path(path).name if path else (
                    "설명 카드" if self.cards.get() and explanation_card(passage) else "자동 검색")
                choices.insert("end", f"{row + 1}. {query} · {label}")
            choices.selection_set(index)
            choices.see(index)
            update_detail()

        def assign():
            selected = choices.curselection()
            if not selected:
                return
            file = filedialog.askopenfilename(parent=window, filetypes=[("영상과 사진", MEDIA_PATTERNS)])
            if file:
                self.overrides[keys[selected[0]]] = file
                self.save_draft()
                refresh(selected[0])

        def clear():
            selected = choices.curselection()
            if selected:
                self.overrides.pop(keys[selected[0]], None)
                self.save_draft()
                refresh(selected[0])

        def copy_image_prompt():
            selected = choices.curselection()
            if selected:
                _, query, passage = keys[selected[0]]
                prompt = ("다음 쇼츠 장면에 어울리는 세로 9:16 이미지 한 장을 만들어 줘. "
                          "장면의 핵심을 보여주는 피사체 하나를 중심에 두고 화면 하단 25%는 "
                          "자막을 놓기 좋게 단순하게 유지해 줘. 이미지에 글자나 워터마크를 넣지 마.\n"
                          f"장면: {passage or query}\n시각적 소재: {query}")
                self.root.clipboard_clear()
                self.root.clipboard_append(prompt)
                messagebox.showinfo("이미지 요청 복사 완료", "ChatGPT에 붙여 넣고 생성한 이미지를 "
                                    "저장한 뒤 이 장면에 파일을 지정하세요.", parent=window)

        controls = ttk.Frame(body)
        controls.pack(fill="x")
        ttk.Button(controls, text="사진·영상 지정", command=assign).pack(side="left")
        ttk.Button(controls, text="자동 선택으로", command=clear).pack(side="left", padx=6)
        ttk.Button(controls, text="AI 이미지 요청 복사", command=copy_image_prompt).pack(side="left")
        ttk.Button(controls, text="완료", command=window.destroy).pack(side="right")
        choices.bind("<<ListboxSelect>>", update_detail)
        refresh()

    def check_connection(self):
        key = self.key.get().strip()
        provider = self.provider.get()
        if not key and provider != "Wikimedia Commons":
            messagebox.showerror("연결 확인", f"{provider} API 키를 먼저 입력해 주세요.")
            return
        self.check.config(state="disabled")

        def worker():
            try:
                if provider == "Wikimedia Commons":
                    commons_photos("waterfall")
                elif provider == "Pixabay":
                    pixabay_hits("nature", key, check_connection=True)
                else:
                    list(pexels_candidates("nature", key, FPS))
            except Exception as error:
                self.root.after(0, messagebox.showerror, "연결 확인 실패", str(error))
            else:
                self.root.after(0, messagebox.showinfo, "연결 확인 완료",
                                f"{provider} 영상 검색 API에 연결했습니다.")
            finally:
                self.root.after(0, self.check.config, {"state": "normal"})

        threading.Thread(target=worker, daemon=True).start()

    def start(self):
        try:
            script, seconds = self.inputs()
            if self.pending_plan is not None:
                self.update_plan()
            media = self.media
            provider = self.provider.get()
            key = self.key.get().strip()
            raw = self.plan.get("1.0", "end-1c").strip()
            if not media and not (script or raw):
                raise ValueError("대본 또는 장면 계획을 입력해 주세요.")
            if len(media) > seconds * 2:
                raise ValueError("선택한 파일 수를 줄이거나 영상 길이를 늘려 주세요.")
            scenes = [] if media else read_plan(raw or automatic_plan(script, seconds), seconds)
            motion, captions, cards = self.motion.get(), self.captions.get(), self.cards.get()
            commons_fallback = self.commons_fallback.get()
            overrides = dict(self.overrides)
            if scenes and not key and provider != "Wikimedia Commons" and not all(
                (index, query, passage) in overrides or (cards and explanation_card(passage))
                for index, ((query, _), passage) in enumerate(zip(scenes, scene_texts(script, len(scenes))))
            ):
                raise ValueError(f"영상이나 사진이 필요한 장면이 있습니다. {provider} API 키를 입력해 주세요.")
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

        def report(text):
            self.root.after(0, self.status.config, {"text": text})

        def worker():
            try:
                render(Path(path), key, scenes, media, seconds, report, provider,
                       script=script, motion=motion, captions=captions, cards=cards,
                       overrides=overrides, commons_fallback=commons_fallback)
            except Exception as error:
                report("제작 중 오류가 발생했습니다.")
                self.root.after(0, messagebox.showerror, "제작 오류", str(error))
            else:
                report("MP4 저장 완료")
                self.root.after(0, messagebox.showinfo, "제작 완료", path)
            finally:
                self.root.after(0, self.go.config, {"state": "normal"})

        threading.Thread(target=worker, daemon=True).start()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
