"""Align the original script to locally transcribed word timestamps."""

from bisect import bisect_left
from difflib import SequenceMatcher
import math
import os
from pathlib import Path
import re
import subprocess
import unicodedata


def spoken_characters(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(char for char in normalized if char.isalnum())


def narrated_stage_passages(script, planned):
    """Map verified visual stages onto contiguous excerpts of the original narration."""
    chunks = [part.strip() for part in re.split(r"(?<=[.!?。])\s+|\n+|(?<=[,，])\s+", script) if part.strip()]
    if len(chunks) < len(planned):
        chunks = script.split()
    if not chunks or len(planned) == 1:
        return [script] if planned else []
    if len(chunks) < len(planned):
        return [*chunks, *([""] * (len(planned)-len(chunks)))]
    weights = [max(1, len(spoken_characters(text))) for text in chunks]
    targets = [max(1, len(spoken_characters(text))) for text in planned]
    prefixes = [0]
    for weight in weights:
        prefixes.append(prefixes[-1] + weight)
    total = sum(targets)

    def features(text):
        words = re.findall(r"[가-힣A-Za-z]{2,}|\d+(?:[,.]\d+)*", text)
        return {re.sub(r"(?:에서는|으로|에서|까지|입니다|은|는|이|가|을|를)$", "", word).replace(",", "")
                for word in words}

    def milestones(text):
        terms = re.findall(r"(\d[\d,]*|백|천|만)\s*(?:번|회|개)", text)
        return {{"백": "100", "천": "1000", "만": "10000"}.get(term, term.replace(",", "")) for term in terms}

    result, cursor, consumed = [], 0, 0
    for index, weight in enumerate(targets[:-1]):
        consumed += weight
        expected = consumed / total
        current, upcoming = features(planned[index]), features(planned[index+1])
        next_counts = milestones(planned[index+1]) - milestones(planned[index])
        maximum = len(chunks) - (len(planned)-index-1)
        def score(cut):
            here, there = features(chunks[cut-1]), features(chunks[cut])
            overlap = (len(here & current) + len(there & upcoming)) - (len(here & upcoming) + len(there & current))
            cue = bool(next_counts & milestones(chunks[cut]))
            return abs(prefixes[cut] / prefixes[-1] - expected) - 0.022 * max(-3, min(3, overlap)) - 0.30 * cue
        cut = min(range(cursor+1, maximum+1), key=score)
        result.append(" ".join(chunks[cursor:cut]))
        cursor = cut
    result.append(" ".join(chunks[cursor:]))
    return result


def clt_stage_passages(script, planned):
    """Keep the introduction, draw, average, repetition and comparison in narration order."""
    if len(planned) not in (5, 6):
        return narrated_stage_passages(script, planned)
    draw = re.search(r"(?:이번에는|이제는|이제|다음에는)\s+한\s*번에\s*(?:다섯|5)\s*개", script)
    if draw:
        average = re.search(r"(?<=뽑아서)\s+(?=평균)|(?<=뽑아)\s+(?=평균)|(?<=[.!?])\s+(?=(?:다섯|5)\s*(?:값|개를)\s*더)", script[draw.start():])
        if average:
            average_at = draw.start() + average.end()
            repeated = re.search(r"(?:이걸|이것을|이\s*과정을|이렇게)\s*(?:[\d,]+|이천)?\s*(?:번\s*)?반복", script[average_at:])
            if repeated:
                repeat_at = average_at + repeated.start()
                compare = re.search(r"(?:이제|이번에는|다음에는)\s*한\s*번에\s*(?:서른|30)\s*개", script[repeat_at:])
                if compare:
                    compare_at = repeat_at + compare.start()
                    boundaries = [0, draw.start(), average_at, repeat_at, compare_at]
                    if len(planned) == 6:
                        end_of_intro = re.search(r"[.?!。]\s+", script[compare_at:])
                        if not end_of_intro:
                            return narrated_stage_passages(script, planned)
                        boundaries.append(compare_at + end_of_intro.end())
                    boundaries.append(len(script))
                    return [script[a:b].strip() for a,b in zip(boundaries, boundaries[1:])]
    return narrated_stage_passages(script, planned)


def speech_phase(windows, elapsed, duration):
    """Advance during speech and hold through longer gaps."""
    if not windows:
        return min(1, max(0, elapsed / max(0.001, duration)))
    available = sum(end-start for start, end in windows)
    voiced = sum(max(0, min(elapsed, end)-start) for start, end in windows)
    return min(1, voiced / available) if available else 0


def stage_speech_phase(spec, index, elapsed, duration):
    clock = spec.get("speech_windows", ())
    return speech_phase(clock[index] if index < len(clock) else (), elapsed, duration)


def speech_markers(windows, count, fps):
    """Place unanchored reveals across voiced time, rather than during pauses."""
    if not windows:
        return [None] * count
    length = sum(end-start for start, end in windows)
    result = []
    for index in range(count):
        budget = index * length / count
        for start, end in windows:
            if budget <= end-start:
                result.append(round((start+budget)*fps))
                break
            budget -= end-start
        if len(result) <= index:
            result.append(round(windows[-1][1]*fps))
    return result


def align_script(cues, timings, duration, fps=30):
    lengths = [[len(spoken_characters(cue)) for cue in scene] for scene in cues]
    script = "".join(spoken_characters(cue) for scene in cues for cue in scene)
    recognized, samples, sample_ends = [], [], []
    for text, start, end in timings:
        word = spoken_characters(text)
        for index, char in enumerate(word):
            recognized.append(char)
            samples.append(start + (end - start) * index / len(word))
            sample_ends.append(start + (end - start) * (index + 1) / len(word))
    if not script or not recognized:
        raise ValueError("대본과 비교할 수 있는 발화가 없습니다.")
    matching = SequenceMatcher(None, script, "".join(recognized), autojunk=False)
    if matching.ratio() < 0.45:
        raise ValueError("녹음과 대본의 내용이 많이 다릅니다. 같은 대본으로 녹음한 파일을 골라 주세요.")
    anchors = {i + offset: samples[j + offset] for i, j, size in matching.get_matching_blocks()
               for offset in range(size)}
    ends = {i + offset + 1: sample_ends[j + offset] for i, j, size in matching.get_matching_blocks()
            for offset in range(size)}
    anchors.setdefault(0, samples[0])
    anchors[len(script)] = min(duration, max(end for _, _, end in timings))
    keys = sorted(anchors)

    def instant(index):
        if index in anchors:
            return anchors[index]
        right_pos = bisect_left(keys, index)
        left, right = keys[right_pos - 1:right_pos + 1]
        fraction = (index - left) / (right - left)
        return anchors[left] + (anchors[right] - anchors[left]) * fraction

    minimums = [max(2, len(scene)) for scene in cues]
    total = math.ceil(duration * fps)
    if sum(minimums) > total:
        raise ValueError("녹음이 너무 짧아 모든 자막을 표시할 수 없습니다.")
    scene_offsets, cursor = [0], 0
    for index, scene in enumerate(lengths[:-1]):
        cursor += sum(scene)
        earliest = scene_offsets[-1] + minimums[index]
        latest = total - sum(minimums[index + 1:])
        scene_offsets.append(min(latest, max(earliest, round(instant(cursor) * fps))))
    scene_offsets.append(total)
    cursor = 0
    result = []
    for scene_index, scene in enumerate(lengths):
        offset, stop = scene_offsets[scene_index:scene_index + 2]
        ranges = []
        first_char = cursor
        last_end = 0
        for cue_index, size in enumerate(scene):
            begin = max(last_end, round(instant(cursor) * fps) - offset)
            cursor += size
            end = round(ends.get(cursor, instant(cursor)) * fps) - offset
            if cue_index == len(scene) - 1:
                end += round(fps * 0.18)
            available = stop - offset - (len(scene) - cue_index - 1)
            begin = min(available - 1, begin)
            end = min(available, max(begin + 1, end))
            ranges.append((begin, end))
            last_end = end
        character_frames = [max(0, min(stop - offset - 1, round(instant(i) * fps) - offset))
                            for i in range(first_char, cursor)]
        speech = []
        for _, start, end in timings:
            left, right = max(0, start-offset/fps), min((stop-offset)/fps, end-offset/fps)
            if right <= left:
                continue
            if speech and left - speech[-1][1] <= 0.16:
                speech[-1][1] = max(speech[-1][1], right)
            else:
                speech.append([left, right])
        result.append({"frames": stop - offset, "offset": offset, "ranges": ranges,
                       "speech": speech,
                       "character_frames": character_frames})
    return result


def focus_frame(passage, keyword, character_frames):
    preferred = [keyword] if keyword else re.findall(
        r"비밀키|복호화|암호화|임계선|영점|결과|\d+(?:\.\d+)?", passage)
    text = spoken_characters(passage)
    for term in reversed(preferred):
        target = spoken_characters(term)
        index = text.find(target) if target else -1
        if 0 <= index < len(character_frames):
            return character_frames[index]
    return None


def transcribe_narration(audio, data_dir, ffmpeg, language=None, *, max_duration=59):
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    try:
        from faster_whisper import WhisperModel
        import numpy as np
    except ImportError:
        raise RuntimeError("음성 분석 구성 요소가 필요합니다. Install-Narration.cmd를 실행해 주세요.") from None
    decoded = subprocess.run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(audio),
        "-map", "0:a:0", "-t", str(max_duration + 1), "-f", "f32le", "-ac", "1", "-ar", "16000", "pipe:1",
    ], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if decoded.returncode:
        raise ValueError("선택한 파일에서 음성을 읽을 수 없습니다. WAV 또는 MP3를 확인해 주세요.")
    samples = np.frombuffer(decoded.stdout, dtype=np.float32)
    duration = len(samples) / 16000
    if not 5 <= duration <= max_duration:
        raise ValueError(f"내레이션은 5초 이상, {max_duration}초 이하로 준비해 주세요.")
    model = WhisperModel("base", device="cpu", compute_type="int8",
                         download_root=str(Path(data_dir) / "speech-models"))
    segments, _ = model.transcribe(samples, language=language, word_timestamps=True,
                                   vad_filter=True, beam_size=3)
    words = [(word.word, word.start, word.end) for segment in segments for word in (segment.words or [])
             if word.start is not None and word.end is not None]
    return words, duration
