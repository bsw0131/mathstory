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


def align_script(cues, timings, duration, fps=30):
    lengths = [[len(spoken_characters(cue)) for cue in scene] for scene in cues]
    script = "".join(spoken_characters(cue) for scene in cues for cue in scene)
    recognized, samples = [], []
    for text, start, end in timings:
        word = spoken_characters(text)
        for index, char in enumerate(word):
            recognized.append(char)
            samples.append(start + (end - start) * index / len(word))
    if not script or not recognized:
        raise ValueError("대본과 비교할 수 있는 발화가 없습니다.")
    matching = SequenceMatcher(None, script, "".join(recognized), autojunk=False)
    if matching.ratio() < 0.45:
        raise ValueError("녹음과 대본의 내용이 많이 다릅니다. 같은 대본으로 녹음한 파일을 골라 주세요.")
    anchors = {i + offset: samples[j + offset] for i, j, size in matching.get_matching_blocks()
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
            end = round(instant(cursor) * fps) - offset
            if cue_index == len(scene) - 1:
                end += round(fps * 0.18)
            available = stop - offset - (len(scene) - cue_index - 1)
            begin = min(available - 1, begin)
            end = min(available, max(begin + 1, end))
            ranges.append((begin, end))
            last_end = end
        character_frames = [max(0, min(stop - offset - 1, round(instant(i) * fps) - offset))
                            for i in range(first_char, cursor)]
        result.append({"frames": stop - offset, "offset": offset, "ranges": ranges,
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
