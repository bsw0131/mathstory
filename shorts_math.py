"""Classify math narration and turn recognized objects into bounded drawing data."""

import ast
from fractions import Fraction
import math
import operator
import re


VISUAL_NAMES = {
    "curve": "함수 그래프", "geometry": "기하 도형", "proof": "논리의 연결",
    "formula": "수식 전개", "definition": "정의 카드", "bars": "수치 비교",
}
LOGIC = r"먼저|가정하면|가정합니다|따라서|그러므로|왜냐하면|반면|예를 들어|결론적으로|정리하면|첫째|둘째|셋째"
MATH_SYMBOLS = str.maketrans({"−": "-", "×": "*", "÷": "/", "π": "p", "²": "2", "³": "3"})
FUNCTIONS = {"sin": math.sin, "cos": math.cos, "tan": math.tan, "sqrt": math.sqrt,
             "log": math.log10, "ln": math.log, "exp": math.exp, "abs": abs}
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
             ast.Div: operator.truediv, ast.Pow: operator.pow}
GEOMETRY_POINTS = {
    "right": ((-1.15, -0.75), (1.15, -0.75), (-1.15, 1.05)),
    "triangle": ((-1.15, -0.75), (1.15, -0.75), (-0.25, 1.05)),
    "rectangle": ((-1.2, -0.725), (1.2, -0.725), (1.2, 0.725), (-1.2, 0.725)),
}


def geometry_data(text):
    return dict(re.findall(
        r"(반지름|밑변|높이|가로|세로|빗변)(?:의 길이)?(?:은|는|이|가)?\s*(-?\d+(?:\.\d+)?)", text))


def geometry_points_for(spec):
    shape = spec["shape"]
    if spec.get("square"):
        return ((-0.9, -0.9), (0.9, -0.9), (0.9, 0.9), (-0.9, 0.9))
    original = GEOMETRY_POINTS[shape]
    records = spec.get("measurements", {})
    names = ("가로", "세로") if shape == "rectangle" else ("밑변", "높이")
    if not all(name in records for name in names):
        return original
    width, height = (float(records[name]) for name in names)
    if not 0 < min(width, height) or not math.isfinite(width + height):
        return original
    scale = min(2.3 / width, 1.8 / height)
    x_min, x_max = min(x for x, _ in original), max(x for x, _ in original)
    y_min, y_max = min(y for _, y in original), max(y for _, y in original)
    return tuple(
        (((x - x_min) / (x_max - x_min) - 0.5) * width * scale,
         ((y - y_min) / (y_max - y_min) - 0.5) * height * scale) for x, y in original)


def geometry_marks(points, narration):
    """Select requested relations using exact coordinates, independently of display scaling."""
    points = [tuple(map(Fraction, map(str, point))) for point in points]
    edges = [(x2 - x, y2 - y) for (x, y), (x2, y2) in zip(points, points[1:] + points[:1])]
    lengths = [x*x + y*y for x, y in edges]
    if not edges or not all(lengths):
        return []
    marks = []
    right = bool(re.search(r"직각|수직|정사각형|직사각형", narration))
    angles = bool(re.search(r"각도|내각|각의 크기|예각|둔각", narration))
    acute_only = "예각" in narration and not re.search(r"둔각|내각|각도|각의 크기", narration)
    obtuse_only = "둔각" in narration and not re.search(r"예각|내각|각도|각의 크기", narration)
    for i, (x, y) in enumerate(edges):
        u, v = edges[i - 1]
        dot = -x*u - y*v
        if right and dot == 0:
            marks.append(("right", i, 1))
        elif angles and x*v != y*u:
            if (not acute_only or dot > 0) and (not obtuse_only or dot < 0):
                marks.append(("angle", i, 1))
    if re.search(r"같은 길이|길이가 같|길이는 같|네 변.*같|등변|정사각형", narration):
        count = 0
        for length in dict.fromkeys(lengths):
            equal = [i for i, value in enumerate(lengths) if value == length]
            if len(equal) > 1:
                count += 1
                marks.extend(("equal", i, count) for i in equal)
    if "평행" in narration:
        remaining = set(range(len(edges)))
        count = 0
        for i, (x, y) in enumerate(edges):
            if i not in remaining:
                continue
            parallel = [j for j in sorted(remaining) if x*edges[j][1] == y*edges[j][0]]
            remaining.difference_update(parallel)
            if len(parallel) > 1:
                count += 1
                marks.extend(("parallel", j, count) for j in parallel)
    if len(points) == 3 and "빗변" in narration:
        for i, (x, y) in enumerate(edges):
            u, v = edges[i - 1]
            if x*u + y*v == 0:
                marks.append(("highlight", (i + 1) % 3, 1))
    if len(points) == 3 and "높이" in narration and edges[0][1] == 0:
        foot = (points[2][0], points[0][1])
        if min(points[0][0], points[1][0]) <= foot[0] <= max(points[0][0], points[1][0]):
            marks.append(("altitude", 2, 1))
    return marks


def geometry_mark_paths(points, marks):
    """Return small strokes in display coordinates, using either screen orientation."""
    paths = []
    center = tuple(sum(pair) / len(points) for pair in zip(*points))
    for kind, i, count in marks:
        a, b, c = points[i - 1], points[i], points[(i + 1) % len(points)]
        if kind == "highlight":
            paths.append((kind, [b, c]))
            continue
        if kind == "altitude":
            y = points[0][1]
            sign = 1 if b[1] > y else -1
            size = abs(b[1] - y) * 0.12
            paths.append((kind, [(b[0], y + sign * size), b]))
            paths.append((kind, [(b[0] - size / 2, y + sign * size), (b[0], y),
                                 (b[0] + size / 2, y + sign * size)]))
            continue
        if kind in {"angle", "right"}:
            u, v = [(p[0] - b[0], p[1] - b[1]) for p in (a, c)]
            radius = 0.14 * min(math.hypot(*u), math.hypot(*v))
            lo, hi = math.atan2(u[1], u[0]), math.atan2(v[1], v[0])
            turn = (hi - lo + math.pi) % math.tau - math.pi
            def radial(angle):
                return b[0] + radius * math.cos(angle), b[1] + radius * math.sin(angle)
            first, last = radial(lo), radial(lo + turn)
            path = ([first, (first[0] + last[0] - b[0], first[1] + last[1] - b[1]), last]
                    if kind == "right" else [radial(lo + turn * j / 16) for j in range(17)])
            paths.append((kind, path))
            continue
        dx, dy = c[0] - b[0], c[1] - b[1]
        length = math.hypot(dx, dy)
        size = min(length, *(math.dist(p, q) for p, q in zip(points, points[1:] + points[:1]))) * 0.065
        ux, uy = dx / length, dy / length
        mx, my = (b[0] + c[0]) / 2, (b[1] + c[1]) / 2
        flip = -1 if (center[0] - mx) * -uy + (center[1] - my) * ux < 0 else 1
        fraction = 0.69 if kind == "parallel" else 0.40
        strokes = count + 1 if kind == "equal" else count
        arrow_direction = -1 if dx < 0 or (dx == 0 and dy < 0) else 1
        for j in range(strokes):
            def local(along, inward):
                offset = length * fraction + (j - (strokes - 1) / 2) * size * 1.05 + along * size
                return b[0] + ux * offset - uy * inward * size * flip, b[1] + uy * offset + ux * inward * size * flip
            path = ([local(0, -0.60), local(0, 0.60)] if kind == "equal" else
                    [local(-0.55 * arrow_direction, 0.35), local(0.12 * arrow_direction, 0.85),
                     local(-0.55 * arrow_direction, 1.35)])
            paths.append((kind, path))
    return paths


def parallelogram_points(shear):
    """Display coordinates of the verified (0,0), u, u+v, v construction."""
    width, height = 2.65, 1.35
    return [(-width / 2 - shear / 2, -height / 2),
            (width / 2 - shear / 2, -height / 2),
            (width / 2 + shear / 2, height / 2),
            (-width / 2 + shear / 2, height / 2)]


def parallelogram_marks(stage):
    if stage == 2:
        return [("angle", i, 1) for i in range(4)]
    if stage == 3:
        return []
    kind = "parallel" if stage == 0 else "equal"
    return [(kind, i, 1 + i % 2) for i in range(4)]
LATEX_BLOCK = re.compile(
    r"(?<!\\)\$\$(?P<display>.*?)\$\$|(?<!\\)\$(?P<inline>[^$\n]+?)\$"
    r"|\\\[(?P<bracket>.*?)\\\]|\\\((?P<paren>.*?)\\\)", re.DOTALL)


def latex_lines(text):
    values = [next(value for value in match.groups() if value is not None)
              for match in LATEX_BLOCK.finditer(text)]
    if not values and not re.search(r"[가-힣]", text) and re.search(r"\\(?:frac|dfrac|sqrt|sum|int|lim|begin|alpha|theta)\b", text):
        values = [text]
    lines = []
    for value in values:
        if re.search(r"[가-힣]", value):
            continue
        value = re.sub(r"\\(?:begin|end)\{(?:aligned|align\*?|gathered|split)\}", "", value)
        for row in re.split(r"\\\\", value):
            row = re.sub(r"\\(?:displaystyle|textstyle)\b", "", row)
            row = " ".join(row.replace("&", "").replace(r"\dfrac", r"\frac").replace(r"\tfrac", r"\frac").split())
            if 0 < len(row) <= 400:
                lines.append(row)
    return lines[:12]


def latex_plain(expression, *, numeric=False):
    result = expression
    for _ in range(8):
        changed = re.sub(r"\\(?:[dt]?frac)\s*\{([^{}]*)\}\s*\{([^{}]*)\}",
                         lambda m: f"({m[1]})/({m[2]})" if numeric else f"{m[1]} / {m[2]}", result)
        changed = re.sub(r"\\sqrt\s*\{([^{}]*)\}", (r"sqrt(\1)" if numeric else r"√(\1)"), changed)
        if changed == result:
            break
        result = changed
    replacements = {"cdot": "*", "times": "*", "div": "/", "pi": "π", "left": "", "right": "",
                    "sin": "sin", "cos": "cos", "tan": "tan", "ln": "ln", "log": "log",
                    "leq": "≤", "geq": "≥", "neq": "≠", "to": "→", "infty": "∞",
                    "theta": "θ", "alpha": "α", "beta": "β", "sum": "∑", "int": "∫", "in": "∈",
                    "pm": "±", "mp": "∓", "quad": " ", "qquad": " ",
                    "mathbb": "", "mathrm": "", "mathbf": "", "text": ""}
    result = re.sub(r"\\([A-Za-z]+)", lambda m: replacements.get(m[1], m[1]), result)
    result = re.sub(r"\\[,;!: ]", " ", result)
    if numeric:
        return result.replace("{", "(").replace("}", ")")
    result = re.sub(r"\^\{?([0-9]+)\}?", lambda m: m[1].translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")), result)
    result = re.sub(r"_\{?([0-9]+)\}?", lambda m: m[1].translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")), result)
    return result.replace("{", "").replace("}", "").replace("*", "×").strip()


def latex_caption(text):
    return LATEX_BLOCK.sub(lambda match: " ".join(latex_plain(line) for line in latex_lines(match[0]))
                           or match[0], text)


def mathtext_formula(value):
    superscripts = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
    value = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+", lambda m: "^{" + m[0].translate(superscripts) + "}", value)
    for symbol, command in {"×": r"\times ", "÷": r"\div ", "−": "-", "π": r"\pi ",
                            "≤": r"\leq ", "≥": r"\geq "}.items():
        value = value.replace(symbol, command)
    return value


def function(expression):
    compact = re.sub(r"\s+", "", expression.lower().replace("²", "^2").replace("³", "^3"))
    compact = compact.translate(MATH_SYMBOLS).replace("^", "**")
    compact = re.sub(r"(?<=\d)(?=[xp(])|(?<=[x)])(?=[x(\d])", "*", compact)
    if len(compact) > 70:
        return None
    try:
        tree = ast.parse(compact, mode="eval")
    except (SyntaxError, ValueError):
        return None

    def compile_term(node):
        if isinstance(node, ast.Constant) and type(node.value) in {float, int} and abs(node.value) <= 10000:
            return lambda _x: node.value
        if isinstance(node, ast.Name) and node.id in {"x", "p", "e"}:
            if node.id == "x":
                return lambda x: x
            value = math.pi if node.id == "p" else math.e
            return lambda _x: value
        if isinstance(node, ast.UnaryOp) and type(node.op) in {ast.UAdd, ast.USub}:
            child = compile_term(node.operand)
            sign = -1 if isinstance(node.op, ast.USub) else 1
            return lambda x: sign * child(x)
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            left, right = compile_term(node.left), compile_term(node.right)
            operation = OPERATORS[type(node.op)]

            def evaluate(x):
                a, b = left(x), right(x)
                if isinstance(node.op, ast.Pow) and (abs(b) > 12 or abs(a) > 10000):
                    raise ValueError
                return operation(a, b)

            return evaluate
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in FUNCTIONS and len(node.args) == 1 and not node.keywords):
            body = compile_term(node.args[0])
            fn = FUNCTIONS[node.func.id]
            return lambda x: fn(body(x))
        raise ValueError

    try:
        return compile_term(tree.body)
    except (ValueError, RecursionError):
        return None


def curve_segments(expression):
    model = function(expression)
    if model is None:
        return []
    chunks, current = [], []
    for step in range(181):
        x = (step - 90) / 30
        try:
            y = model(x)
            if not isinstance(y, (float, int)) or not math.isfinite(y) or abs(y) > 12:
                raise ValueError
        except (ArithmeticError, TypeError, ValueError):
            y = None
        if y is None or current and abs(y - current[-1][1]) > 6:
            if len(current) > 1:
                chunks.append(current)
            current = []
        if y is not None:
            current.append((x, y))
    if len(current) > 1:
        chunks.append(current)
    return chunks


def math_visual(text):
    text = " ".join(text.split())
    if not text:
        return None
    explicit = latex_lines(text)
    if explicit:
        if len(explicit) == 1:
            graph_tex = re.match(r"(?:y|f\s*\(x\))\s*=\s*(.+)", explicit[0])
            if graph_tex:
                segments = curve_segments(latex_plain(graph_tex[1], numeric=True))
                if segments:
                    return curve_visual(latex_plain(explicit[0]), segments, explicit[0])
        return {"kind": "formula", "title": "수식" if len(explicit) == 1 else "수식의 전개",
                "lines": [latex_plain(line) for line in explicit], "latex_lines": explicit}
    if re.search(r"가정|전제|왜냐하면", text) and re.search(r"따라서|그러므로|결론", text):
        content = re.sub(r"^(?:먼저\s*[,，]?\s*)?가정합니다[.!?。]\s*", "", text)
        steps = [s.strip(" .!?。") for s in re.split(r"(?<=[.!?。])\s+|(?=따라서|그러므로|결론적으로)", content)]
        steps = [step for step in steps if 3 <= len(step) <= 52]
        if 2 <= len(steps) <= 4:
            return {"kind": "proof", "title": "전제에서 결론까지", "lines": steps}
    graph = re.search(r"(?:\by|f\s*\(x\))\s*=\s*([0-9A-Za-zπ().^²³+−\-*/×÷\s]{1,70})", text, re.IGNORECASE)
    if graph:
        expression = graph[1].strip().rstrip(".")
        segments = curve_segments(expression)
        if segments:
            return curve_visual("y = " + expression, segments, mathtext_formula("y = " + expression))
    if re.search(r"피타고라스|직각\s*삼각형", text):
        return {"kind": "geometry", "title": "직각삼각형의 세 변", "shape": "right",
                "formula": "a² + b² = c²" if re.search(r"피타고라스|제곱|빗변", text) else "",
                "labels": ["a", "b", "c"], "measurements": geometry_data(text)}
    if re.search(r"원(?:의|에서|을|은)|반지름|원주율", text) and re.search(r"반지름|넓이|지름|둘레", text):
        formula = "A = πr²" if "넓이" in text else "C = 2πr" if "둘레" in text or "원주" in text else "d = 2r" if "지름" in text else ""
        return {"kind": "geometry", "title": "원의 넓이" if "넓이" in text else "원과 반지름",
                "shape": "circle", "formula": formula, "labels": ["r"], "measurements": geometry_data(text),
                "rotate_radius": bool(re.search(r"반지름.*(?:움직|회전|돌)", text))}
    if "정사각형" in text:
        side = re.search(r"(?:한\s*변|변\s*하나)(?:의\s*길이)?\s*(?:가|는|이|은)?\s*(\d+(?:\.\d+)?)", text)
        return {"kind": "geometry", "title": "정사각형", "shape": "rectangle",
                "formula": "", "labels": ["a", "a"],
                "measurements": {"가로": side[1], "세로": side[1]} if side else {},
                "square": True}
    if "직사각형" in text and re.search(r"넓이|가로|세로|평행|수직|직각|각도|같은 길이", text):
        return {"kind": "geometry", "title": "직사각형의 넓이", "shape": "rectangle",
                "formula": "A = w × h" if "넓이" in text else "", "labels": ["w", "h"],
                "measurements": geometry_data(text)}
    if re.search(r"삼각형", text) and re.search(r"밑변|높이|넓이|각도|내각|예각|둔각", text):
        return {"kind": "geometry", "title": "삼각형의 넓이", "shape": "triangle",
                "formula": "A = bh / 2" if "넓이" in text else "", "labels": ["b", "h"],
                "measurements": geometry_data(text)}
    equations = re.findall(r"(?<!\w)(?:[0-9a-dxX][0-9a-dxX ^²³+−\-×÷*/().]*?)\s*=\s*"
                           r"[0-9a-dxX+−\-][0-9a-dxX ^²³+−\-×÷*/().]*", text)
    equations = list(dict.fromkeys(equation.strip().rstrip(".") for equation in equations
                                   if len(equation.strip()) <= 44))
    arithmetic = re.search(r"(\d{1,6})(?:과|와|에|에서)\s*(\d{1,6})(?:을|를|으로|로)?\s*"
                           r"(곱하면|더하면|빼면|나누면)\s*(-?\d{1,9}(?:\.\d+)?)", text)
    if arithmetic and not equations:
        a, b, verb, value = arithmetic.groups()
        sign = {"곱하면": "×", "더하면": "+", "빼면": "−", "나누면": "÷"}[verb]
        equations = [f"{a} {sign} {b} = {value}"]
    if equations:
        return {"kind": "formula", "title": "식의 계산" if len(equations) == 1 else "수식의 전개",
                "lines": equations[:4]}
    definition = re.search(r"^(.{1,18}?)란\s+([^.!?。]{4,56})", text)
    if definition:
        return {"kind": "definition", "title": definition[1].strip() + "란?", "lines": [definition[2].strip()]}
    return None


def curve_visual(display, segments, latex):
    largest = max(abs(y) for points in segments for _, y in points)
    bound = next((value for value in (1, 2, 4, 6, 8, 12) if value >= largest), 12)
    return {"kind": "curve", "title": "함수의 그래프", "formula": display, "latex": latex,
            "segments": segments, "bound": bound}


def group_beats(lines, count):
    if len(lines) <= count:
        return lines + [""] * (count - len(lines))
    markers = [bool(re.match(LOGIC, line)) or math_visual(line) is not None for line in lines]
    sizes = [max(1, len(line)) for line in lines]
    groups = []
    start = 0
    remaining = sum(sizes)
    for group in range(count - 1):
        limit = len(lines) - (count - group - 1)
        target = remaining / (count - group)
        size, options = 0, []
        for end in range(start + 1, limit + 1):
            size += sizes[end - 1]
            penalty = abs(size - target) / max(1, target) - (0.22 if markers[end] else 0)
            options.append((penalty, end, size))
            if size > target * 1.55:
                break
        _, end, consumed = min(options)
        groups.append(" ".join(lines[start:end]))
        remaining -= consumed
        start = end
    groups.append(" ".join(lines[start:]))
    return groups


def join_proof_lines(lines):
    result = []
    index = 0
    while index < len(lines):
        current = lines[index]
        if re.match(r"(?:먼저\s+)?(?:가정|전제)", current):
            for stop in range(index + 1, min(index + 4, len(lines))):
                if re.match(r"따라서|그러므로|결론적으로", lines[stop]):
                    merged = " ".join(lines[index:stop + 1])
                    if (math_visual(merged) or {}).get("kind") == "proof":
                        current, index = merged, stop
                    break
        result.append(current)
        index += 1
    return result


def step_frames(frames, count, anchors=()):
    """Place one visible step at a time, preserving room for the final step."""
    if count < 1:
        return []
    hold = max(1, min(24, frames // count))
    starts = [0]
    for index in range(1, count):
        anchor = anchors[index] if index < len(anchors) else None
        desired = round(index * frames / count) if anchor is None else anchor
        earliest = starts[-1] + hold
        latest = frames - (count - index) * hold
        starts.append(max(starts[-1], min(latest, max(earliest, desired))))
    return starts
