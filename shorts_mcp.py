"""Local stdio MCP tools for verified statistics video projects."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import json
import math
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

HERE = Path(__file__).resolve().parent
runtime_paths = [str(path) for path in (HERE / ".runtime", HERE.parent / "work" / "runtime") if path.is_dir()]
sys.path[:0] = runtime_paths
if runtime_paths:
    os.environ["PYTHONPATH"] = os.pathsep.join(runtime_paths + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))

import shorts_maker as video
from shorts_repair import repair_script
from shorts_statistics import PACE_OPTIONS, validate_statistics_scene

FORMATS = {"shorts": video.SHORTS, "landscape": video.LONGFORM}
ENGINES = {"auto": "자동 선택", "manim": "Manim 우선", "matplotlib": "Matplotlib 우선", "vector": "기본 벡터"}
PACINGS = dict(zip(("normal", "slow", "fast"), PACE_OPTIONS))
PROTOCOL = "2025-06-18"


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("올바른 프로젝트 또는 작업 ID를 사용해 주세요.")
    return value


def atomic_json(path, data):
    temporary = path.with_name(f".{uuid4().hex}.json")
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class VideoProjects:
    def __init__(self, root):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.jobs = {}

    def project(self, project_id):
        folder = self.root / identifier(project_id)
        if folder.resolve().parent != self.root:
            raise ValueError("프로젝트 경로가 올바르지 않습니다.")
        path = folder / "project.json"
        if not path.is_file():
            raise ValueError("저장된 프로젝트를 찾을 수 없습니다.")
        return folder, json.loads(path.read_text(encoding="utf-8"))

    def presets(self):
        path = self.root / "presets.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def prepared(self, project):
        _, notes, plan = repair_script(project["script"], title=project["title"])
        if not plan or not all(video.statistics_topic(spec) for spec in plan[1]):
            raise ValueError("지원하는 확률·통계 주제의 대본을 입력해 주세요.")
        passages, specs = plan
        for spec in specs:
            if spec["kind"] == "statistics":
                validate_statistics_scene(spec)
        scenes = video.structured_scene_layout(plan, project["seconds"], project["script"])
        keys = [(i, query, passages[i]) for i, (query, _) in enumerate(scenes)]
        edits = {key: project["edits"].get(str(i+1), {}) for i, key in enumerate(keys)}
        timeline = video.scene_timeline(scenes, passages, edits, None, FORMATS[project["format"]])
        return passages, specs, scenes, edits, timeline, notes

    def create_project(self, script, title="", seconds=None, format="shorts"):
        if not script.strip() or len(script) > 16000 or len(title) > 100:
            raise ValueError("대본은 1~16,000자, 제목은 100자 이내로 입력해 주세요.")
        limit = video.FORMAT_LIMITS[FORMATS[format]]
        seconds = min(limit, video.estimated_seconds(script)) if seconds is None else seconds
        if not 5 <= seconds <= limit:
            raise ValueError(f"영상 길이는 5~{limit}초로 입력해 주세요.")
        video.validate_scene_heading(title, script)
        project_id = uuid4().hex
        project = {"script": script.strip(), "title": title.strip(), "seconds": seconds, "format": format, "edits": {}}
        self.prepared(project)
        folder = self.root / project_id
        folder.mkdir()
        atomic_json(folder / "project.json", project)
        return self.list_scenes(project_id)

    def list_scenes(self, project_id):
        _, project = self.project(project_id)
        passages, specs, _, edits, timeline, notes = self.prepared(project)
        _, _, plan = repair_script(project["script"], title=project["title"])
        passages = video.planned_display_passages(project["script"], plan)
        defaults = self.presets()
        return {"project_id": project_id, "title": project["title"],
                "scenes": [{"scene": i+1, "topic": video.statistics_topic(spec),
                            "narration": passage, "seconds": round(row["frames"]/video.FPS, 2),
                            "settings": edit, "effective": video.scene_preferences(spec, edit, defaults)}
                           for i, (spec, passage, row, edit) in enumerate(zip(specs, passages, timeline, edits.values()))],
                "verification_notes": notes}

    def edit_scene(self, project_id, scene, heading=None, seconds=None, pace=None, engine=None):
        folder, project = self.project(project_id)
        passages, specs, _, _, _, _ = self.prepared(project)
        if not 1 <= scene <= len(specs):
            raise ValueError("초안에 있는 장면 번호를 선택해 주세요.")
        settings = dict(project["edits"].get(str(scene), {}))
        if heading is not None:
            if len(heading) > 26:
                raise ValueError("장면 제목은 26자 이내로 입력해 주세요.")
            video.validate_scene_heading(heading, passages[scene-1])
            settings["heading"] = heading
        if seconds is not None:
            if not math.isfinite(seconds) or not .5 <= seconds <= video.FORMAT_LIMITS[FORMATS[project["format"]]]:
                raise ValueError("해당 형식에 맞는 장면 길이를 입력해 주세요.")
            settings["seconds"] = seconds
        if pace:
            settings["pace"] = PACINGS[pace]
        if engine:
            if specs[scene-1]["kind"] != "statistics":
                raise ValueError("원주율 점 찍기는 기본 벡터 렌더러를 사용합니다.")
            settings["engine"] = ENGINES[engine]
        project["edits"][str(scene)] = settings
        self.prepared(project)
        atomic_json(folder / "project.json", project)
        return self.list_scenes(project_id)

    def save_topic_preset(self, project_id, scene):
        _, project = self.project(project_id)
        _, specs, _, _, _, _ = self.prepared(project)
        if not 1 <= scene <= len(specs):
            raise ValueError("초안에 있는 장면 번호를 선택해 주세요.")
        topic = video.statistics_topic(specs[scene-1])
        settings = project["edits"].get(str(scene), {})
        preferences = {name: settings[name] for name in ("pace", "engine") if name in settings}
        if not preferences:
            raise ValueError("먼저 장면의 속도 또는 렌더러를 수정해 주세요.")
        presets = self.presets()
        presets[topic] = {**presets.get(topic, {}), **preferences}
        atomic_json(self.root / "presets.json", presets)
        return {"topic": topic, "preset": presets[topic]}

    def queue_render(self, project_id, scene=None):
        folder, project = self.project(project_id)
        _, specs, scenes, edits, _, _ = self.prepared(project)
        if scene is not None and not 1 <= scene <= len(specs):
            raise ValueError("초안에 있는 장면 번호를 선택해 주세요.")
        presets = self.presets()
        job_id = uuid4().hex
        label = f"scene-{scene}" if scene is not None else "video"
        output = folder / f"{label}-{job_id[:8]}.mp4"
        latest = {"progress": "대기 중"}

        def work():
            cache = folder / "render-cache"
            cache.mkdir(exist_ok=True)
            def report(message):
                latest["progress"] = message
            video.render(output, scenes, [], project["seconds"], report, script=project["script"],
                         title=project["title"], motion=True, captions=True, cards=True, edits=edits,
                         preview_index=scene-1 if scene is not None else None, structured_preview=True,
                         video_format=FORMATS[project["format"]], cache_dir=cache, presets=presets)
            return str(output)

        self.jobs[job_id] = (self.executor.submit(work), latest)
        return {"job_id": job_id, "status": "queued"}

    def render_scene(self, project_id, scene):
        return self.queue_render(project_id, scene)

    def render_video(self, project_id):
        return self.queue_render(project_id)

    def job_status(self, job_id):
        job = self.jobs.get(identifier(job_id))
        if job is None:
            raise ValueError("현재 서버 실행에서 시작한 작업을 찾을 수 없습니다.")
        future, latest = job
        if not future.done():
            return {"job_id": job_id, "status": "running" if future.running() else "queued", **latest}
        try:
            path = future.result()
        except Exception as error:
            return {"job_id": job_id, "status": "failed", "error": str(error)}
        return {"job_id": job_id, "status": "complete", "video": path}


STRING = {"type": "string"}
NUMBER = {"type": "number"}
INTEGER = {"type": "integer"}
PROJECT = {"project_id": STRING}
SCENE = {**PROJECT, "scene": INTEGER}


def schema(name, description, properties, required):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": required, "additionalProperties": False}}


TOOLS = {tool["name"]: tool for tool in (
    schema("create_project", "대본을 검증하고 새 확률·통계 영상 초안을 저장합니다.",
           {"script": STRING, "title": STRING, "seconds": INTEGER, "format": {**STRING, "enum": list(FORMATS)}}, ["script"]),
    schema("list_scenes", "초안의 장면 설명, 길이와 설정을 확인합니다.", PROJECT, ["project_id"]),
    schema("edit_scene", "한 장면의 제목, 길이, 속도 또는 렌더러를 검증하고 저장합니다.",
           {**SCENE, "heading": STRING, "seconds": NUMBER, "pace": {**STRING, "enum": list(PACINGS)},
            "engine": {**STRING, "enum": ["manim", "matplotlib"]}}, ["project_id", "scene"]),
    schema("save_topic_preset", "선택한 장면의 속도와 렌더러를 이후 같은 주제 초안에 재사용합니다.",
           SCENE, ["project_id", "scene"]),
    schema("render_scene", "선택한 장면 MP4 작업을 등록합니다. job_status로 결과를 확인합니다.",
           SCENE, ["project_id", "scene"]),
    schema("render_video", "전체 MP4 작업을 등록합니다. job_status로 결과를 확인합니다.", PROJECT, ["project_id"]),
    schema("job_status", "렌더링 상태, 검증된 MP4 경로 또는 오류를 확인합니다.", {"job_id": STRING}, ["job_id"]),
)}


def tool_result(projects, params):
    try:
        if not isinstance(params, dict) or not isinstance(params.get("name"), str) or params["name"] not in TOOLS:
            raise ValueError("등록된 제작 도구를 선택해 주세요.")
        name = params["name"]
        arguments = params.get("arguments", {})
        rules = TOOLS[name]["inputSchema"]
        properties = rules["properties"]
        if (not isinstance(arguments, dict) or set(arguments)-properties.keys()
                or set(rules["required"])-arguments.keys()):
            raise ValueError("도구에 필요한 입력을 확인해 주세요.")
        allowed_types = {"string": (str,), "integer": (int,), "number": (int,float)}
        for key, value in arguments.items():
            rule = properties[key]
            if type(value) not in allowed_types[rule["type"]] or ("enum" in rule and value not in rule["enum"]):
                raise ValueError(f"{key} 입력이 올바르지 않습니다.")
        data = getattr(projects, name)(**arguments)
        return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                "structuredContent": data, "isError": False}
    except (ValueError, RuntimeError, OSError, ArithmeticError) as error:
        return {"content": [{"type": "text", "text": str(error)}], "isError": True}


def serve(projects, incoming, outgoing):
    for line in incoming:
        request_id = None
        try:
            request = json.loads(line)
        except (ValueError, UnicodeError):
            reply = {"error": {"code": -32700, "message": "Invalid JSON"}}
        else:
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
                reply = {"error": {"code": -32600, "message": "Invalid request"}}
            elif "id" not in request:
                continue
            else:
                request_id, method = request["id"], request["method"]
                if method == "initialize":
                    reply = {"result": {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                                        "serverInfo": {"name": "statistics-video", "version": "1.0.0"}}}
                elif method == "ping":
                    reply = {"result": {}}
                elif method == "tools/list":
                    reply = {"result": {"tools": list(TOOLS.values())}}
                elif method == "tools/call":
                    reply = {"result": tool_result(projects, request.get("params"))}
                else:
                    reply = {"error": {"code": -32601, "message": "Method not found"}}
        outgoing.write(json.dumps({"jsonrpc": "2.0", "id": request_id, **reply}, ensure_ascii=False) + "\n")
        outgoing.flush()


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    protocol_stream = sys.stdout
    root = Path(os.environ.get("SHORTS_MCP_PROJECTS", HERE / "mcp-projects"))
    with redirect_stdout(sys.stderr):
        projects = VideoProjects(root)
        try:
            serve(projects, sys.stdin, protocol_stream)
        finally:
            projects.executor.shutdown(cancel_futures=True)
