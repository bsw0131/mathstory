"""Recover a verified script without rendering unsupported mathematical claims."""

from fractions import Fraction
import math
import random
import re

from shorts_math import geometry_marks, math_visual
from shorts_statistics import statistics_plan, topic_for
from shorts_verify import (
    ARITHMETIC, EQUATION, SIGNS, MathVerificationError, equation_solution,
    math_package, parse_exact, validate_text,
)


def rearrangement(a, b):
    """Prove the four-corner dissection using exact rational coordinates."""
    a, b = Fraction(a), Fraction(b)
    if not (0 < a <= 10_000 and 0 < b <= 10_000):
        raise ValueError("직각변의 길이가 지원 범위를 벗어납니다.")
    side = a + b
    inner = ((a, Fraction(0)), (side, a), (b, side), (Fraction(0), b))
    vectors = [(q[0] - p[0], q[1] - p[1]) for p, q in zip(inner, (*inner[1:], inner[0]))]
    c2 = a * a + b * b
    if any(x * x + y * y != c2 for x, y in vectors):
        raise ValueError("중앙 사각형의 네 변을 검증하지 못했습니다.")
    if any(x * u + y * v for (x, y), (u, v) in zip(vectors, (*vectors[1:], vectors[0]))):
        raise ValueError("중앙 사각형의 직각을 검증하지 못했습니다.")
    area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(inner, (*inner[1:], inner[0]))) / 2
    if area != c2 or side * side != area + 4 * a * b / 2:
        raise ValueError("넓이 분할을 검증하지 못했습니다.")
    return side, inner, c2


def verified_area_equations():
    """Check the actual display rows against the independently constructed area model."""
    rows = [
        ("큰 정사각형 − 네 삼각형", "(a+b)^2-2*a*b", "c^2"),
        ("완전제곱식 전개", "(a+b)^2", "a^2+2*a*b+b^2"),
        ("대입 · 양변에서 2ab 빼기", "a^2+2*a*b+b^2-2*a*b", "c^2"),
        ("피타고라스 정리", "a^2+b^2", "c^2"),
    ]
    sp = math_package()
    a, b, c = sp.symbols("a b c", real=True)
    expected = (a + b) ** 2 - 4 * (a * b / 2) - c ** 2
    equations = []
    for index, (heading, left, right) in enumerate(rows):
        lhs, _ = parse_exact(left)
        rhs, _ = parse_exact(right)
        # The identity holds for all a,b. The other rows express the area relation.
        reference = 0 if index == 1 else expected
        if sp.expand(lhs - rhs - reference) != 0:
            raise MathVerificationError(f"{heading} 수식이 넓이 증명과 일치하지 않습니다.")
        tex = f"{left}={right}".replace("2*a*b", "2ab")
        display = re.sub(r"([+=-])", r" \1 ", tex).replace("-", "−").replace("^2", "²")
        equations.append({"heading": heading, "tex": tex, "display": display})
    return equations


def pythagorean_repair(script):
    if "피타고라스" not in script or not re.search(r"증명|배치|넓이", script):
        return None
    sides = re.search(r"(?:두\s*)?직각변[^.!?\n]{0,22}?(-?\d+(?:\.\d+)?)(?:과|와)\s*(-?\d+(?:\.\d+)?)", script)
    a, b = (map(Fraction, sides.groups()) if sides else (Fraction(3), Fraction(4)))
    if min(a, b) <= 0 or max(a, b) > 10_000:
        a, b = Fraction(3), Fraction(4)
    side, inner, c2 = rearrangement(a, b)
    # The numbers below all come from the same exact construction.
    half = a * b / 2
    total = 4 * half
    large = side * side
    root_n, root_d = math.isqrt(c2.numerator), math.isqrt(c2.denominator)
    c = str(Fraction(root_n, root_d)) if root_n ** 2 == c2.numerator and root_d ** 2 == c2.denominator else f"√({c2})"
    passages = [
        f"두 직각변의 길이가 {a}와 {b}인 직각삼각형을 하나 준비합니다. 빗변의 길이를 c라고 두겠습니다.",
        f"한 변이 {side}인 정사각형의 네 모서리에 같은 직각삼각형을 놓습니다. "
        "가운데 남은 사각형은 네 변이 모두 빗변과 같고 네 각이 직각이어서 정사각형입니다.",
        f"큰 정사각형의 넓이는 {large}, 네 삼각형의 넓이 합은 {total}입니다. "
        f"따라서 가운데 정사각형의 넓이는 {large}에서 {total}을 뺀 {c2}입니다.",
        "큰 정사각형의 넓이 a 더하기 b의 제곱에서 네 삼각형의 넓이 2ab를 빼면 가운데 정사각형의 넓이 c의 제곱입니다. "
        "a 더하기 b의 제곱을 전개합니다. 이 식을 넓이 관계에 대입하고 양변에서 2ab를 빼면 "
        f"a의 제곱 더하기 b의 제곱은 c의 제곱입니다. 이 예에서 빗변은 {c}입니다.",
    ]
    spec = {"kind": "rearrangement", "title": "피타고라스 정리의 넓이 증명",
            "a": str(a), "b": str(b), "side": str(side), "c": c, "area": str(c2),
            "outer_area": str(large), "triangles_area": str(total), "triangle_area": str(half),
            "equations": verified_area_equations(),
            "marks": geometry_marks(inner, passages[1]),
            "triangle_marks": geometry_marks([inner[0], (side, 0), inner[1]], passages[0]),
            "points": [[float(x / side), float(y / side)] for x, y in inner]}
    return "\n".join(passages), passages, [{**spec, "stage": i} for i in range(len(passages))]


def exact_display(value):
    return str(math_package().simplify(value))


def repair_line(line, previous):
    sp = math_package()
    area = re.fullmatch(
        r"(.*?삼각형의 넓이는\s*)(\d+(?:\.\d+)?)\s*곱하기\s*(\d+(?:\.\d+)?)"
        r"\s*나누기\s*2\s*,?\s*(?:즉\s*)?-?\d+(?:\.\d+)?\s*입니다\.?",
        line.strip(),
    )
    if area:
        _, base, height = area.groups()
        result = Fraction(base) * Fraction(height) / 2
        return f"{base} × {height} ÷ 2 = {result}"

    def arithmetic(match):
        left, right, relation, _ = match.groups()
        try:
            value, _ = parse_exact(f"{left}{SIGNS[relation[0]]}({right})")
            return f"${left} {SIGNS[relation[0]]} ({right}) = {exact_display(value)}$"
        except MathVerificationError:
            return match[0]

    fixed = ARITHMETIC.sub(arithmetic, line)
    if fixed != line:
        return fixed
    if "소수는" in line and "1과" in line and "자기 자신" in line and "1보다 큰" not in line:
        return "소수는 1보다 큰 자연수 중 약수가 1과 자기 자신, 두 개뿐인 수입니다."

    for match in EQUATION.finditer(line):
        left, operator, right = match.groups()
        if operator != "=":
            continue
        try:
            lhs, _ = parse_exact(left)
            rhs, _ = parse_exact(right)
        except MathVerificationError:
            continue
        if not lhs.free_symbols and not rhs.free_symbols:
            if sp.simplify(lhs - rhs).is_zero is not True:
                return line[:match.start(3)] + exact_display(lhs) + line[match.end(3):]
        elif lhs.is_Symbol and not rhs.free_symbols:
            for past in reversed(previous):
                first = next(EQUATION.finditer(past), None)
                if not first or first[2] != "=":
                    continue
                try:
                    answer = equation_solution(first[1], first[3], "=")
                except MathVerificationError:
                    break
                if answer and answer[0] == lhs and isinstance(answer[1], sp.FiniteSet) and len(answer[1]) == 1:
                    return line[:match.start(3)] + exact_display(next(iter(answer[1]))) + line[match.end(3):]
                break
    if re.search(r"그래프|지나|좌표|꼭짓점", line):
        point = re.search(r"\((-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)\)", line)
        if point:
            for candidate in [line, *reversed(previous)]:
                spec = math_visual(candidate)
                if not spec or spec["kind"] != "curve":
                    continue
                try:
                    fn, excluded = parse_exact((spec.get("latex") or spec["formula"]).partition("=")[2])
                    variable = sp.Symbol("x", real=True)
                    x = sp.Rational(point[1])
                    if "꼭짓점" in line:
                        poly = fn.as_poly(variable)
                        if poly is None or poly.degree() != 2:
                            break
                        x = -poly.nth(1) / (2 * poly.nth(2))
                    if any(sp.simplify(part.subs(variable, x)).is_zero for part in excluded):
                        break
                    y = sp.simplify(fn.subs(variable, x))
                    if x.is_Rational and y.is_Rational and y.q == 1 and x.q == 1:
                        return line[:point.start()] + f"({x}, {y})" + line[point.end():]
                except MathVerificationError:
                    pass
                break
    return None


def monte_carlo_points(count, seed):
    """Sample the square uniformly, using an exact integer test for the circle."""
    rng = random.Random(seed)
    radius = 1 << 26
    points = []
    for _ in range(count):
        x, y = (rng.randrange(-radius, radius) for _ in range(2))
        points.append((x / radius, y / radius, x*x + y*y <= radius*radius))
    return points


def is_monte_carlo_pi(script):
    return (bool(re.search(r"원주율|파이|π", script))
            and bool(re.search(r"몬테\s*카를로|(?:무작위|랜덤)[^.!?\n]*점|점을[^.!?\n]*(?:무작위|랜덤)", script))
            and bool(re.search(r"정사각형|원의?\s*넓이|원\s*안", script)))


def monte_carlo_plan(script):
    if not is_monte_carlo_pi(script):
        return None
    requested = sorted({int(value.replace(",", "")) for value in
                        re.findall(r"(?<!\d)(\d{1,3}(?:,\d{3})+|\d{2,5})\s*(?=개|,\s+)", script)
                        if 10 <= int(value.replace(",", "")) <= 10_000})
    counts = (requested or [100, 1000, 10000])[:6]
    seed = 42
    points = monte_carlo_points(counts[-1], seed)
    try:
        import numpy as np
    except ImportError:
        numerical_check = False
    else:
        coordinates = np.asarray([(x, y) for x, y, _ in points]) * (1 << 26)
        coordinates = coordinates.astype(np.int64)
        numerical_check = np.array_equal((coordinates ** 2).sum(axis=1) <= (1 << 52),
                                         np.asarray([inside for _, _, inside in points]))
        if not numerical_check:
            raise MathVerificationError("몬테카를로 표본의 위치와 원 내부 집계가 일치하지 않습니다.")
    passages = [
        "한 변의 길이가 2인 정사각형 안에 반지름이 1인 원을 그립니다. 정사각형의 넓이는 4이고 원의 넓이는 파이입니다.",
        "정사각형 안에서 점을 균일하게 뽑으면, 점이 원 안에 들어갈 확률은 두 넓이의 비인 파이 나누기 4입니다.",
    ]
    title = "점으로 구하는 원주율"
    spec = {"kind": "monte-carlo-pi", "title": title, "seed": seed, "numpy_checked": numerical_check}
    specs = [{**spec, "stage": 0}, {**spec, "stage": 1}]
    previous = 0
    for i, count in enumerate(counts):
        inside = sum(point[2] for point in points[:count])
        estimate = float(Fraction(4 * inside, count))
        passage = (f"점을 {count:,}개 찍었더니 원 안에 {inside:,}개가 들어갔습니다. "
                   f"이 비율에 4를 곱하면 약 {estimate:.4f}입니다.")
        if i == len(counts) - 1:
            passage += " 점을 더 많이 찍으면 일반적으로 추정이 안정되지만 매번 더 가까워지는 것은 아닙니다."
        passages.append(passage)
        specs.append({**spec, "stage": 2, "previous": previous, "count": count})
        previous = count
    return "\n".join(passages), passages, specs


def parallelogram_plan(script):
    if "평행사변형" not in script or not re.search(r"대변|평행|대각선|마주\s*보는|이웃한", script):
        return None
    selected = [0]
    for stage, pattern in ((1, r"길이|등변"), (2, r"각도|각의|내각|\d+\s*도"),
                           (3, r"대각선|이등분|교점"), (4, r"움직|변형|모양.*바꾸")):
        if re.search(pattern, script):
            selected.append(stage)
    sp = math_package()
    width, height = sp.symbols("w h", positive=True)
    shear = sp.Symbol("s", real=True)
    a, b, c, d = map(sp.Matrix, [(0, 0), (width, 0), (width + shear, height), (shear, height)])
    if b - a != c - d or c - b != d - a or a + c != b + d:
        raise MathVerificationError("평행사변형의 변 또는 대각선 관계를 검증하지 못했습니다.")
    u, v = b - a, d - a
    cosine = u.dot(v) / (u.norm() * v.norm())
    if sp.simplify(cosine.subs(shear, height / sp.sqrt(3))) != sp.Rational(1, 2):
        raise MathVerificationError("예시의 60도 각도를 검증하지 못했습니다.")
    if (c - d).dot(a - d) != -u.dot(v) or (d - c).dot(b - c) != u.dot(v):
        raise MathVerificationError("평행사변형의 마주 보는 각과 이웃각을 검증하지 못했습니다.")
    passages = [
        "평행사변형은 두 쌍의 마주 보는 변이 각각 평행한 사각형입니다.",
        "마주 보는 변의 길이는 각각 같습니다. 두 줄 눈금끼리 길이가 같고, 세 줄 눈금끼리 길이가 같습니다.",
        "마주 보는 각의 크기는 같습니다. 한쪽이 60도라면 맞은편도 60도입니다. 이웃한 각은 120도이므로 합이 180도입니다.",
        "두 대각선이 만나는 점을 표시해 볼까요? 교점은 각각의 대각선을 길이가 같은 두 부분으로 나눕니다.",
        "두 쌍의 대변이 평행하도록 모양을 바꾸면, 대변의 길이 관계와 각의 관계, 대각선의 이등분이 그대로 유지됩니다.",
    ]
    specs = [{"kind": "parallelogram", "title": "평행사변형의 성질", "stage": stage,
              "stages": selected} for stage in selected]
    narration = [passages[stage] for stage in selected]
    return "\n".join(narration), narration, specs


STRUCTURED_PLANNERS = (
    (monte_carlo_plan, "몬테카를로 · 균일 표본과 원 내부 점의 실제 집계로 장면을 구성했습니다."),
    (statistics_plan, "확률·통계 · 재현 가능한 계산 결과와 그래프로 장면을 구성했습니다."),
    (parallelogram_plan, "평행사변형 · 대변, 각, 대각선 관계를 검산한 도형으로 장면을 구성했습니다."),
)


def repair_script(script, *, title=""):
    """Return verified text, audit notes, and optional structured visual plans."""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", script) if block.strip()]
    distinct_statistics = {topic for block in blocks if (topic := topic_for(block))}
    related_clt = (distinct_statistics <= {"clt", "distribution"}
                   and topic_for(title + "\n" + script) == "clt"
                   and bool(re.search(r"표본|뽑|평균", script)))
    if len(blocks) > 1 and ((len(distinct_statistics) > 1 and not related_clt) or (any(
            is_monte_carlo_pi(block) or topic_for(block) or "평행사변형" in block for block in blocks) and any(
            re.search(r"(?<![A-Za-z])RSA(?![A-Za-z])|피타고라스|일차방정식|함수\s*그래프", block, re.IGNORECASE)
            for block in blocks))):
        passages, specs, notes = [], [], []
        for block in blocks:
            corrected, changes, plan = repair_script(block)
            notes.extend(changes)
            if plan:
                scene_passages, scene_specs = plan
                passages.extend(scene_passages)
                specs.extend(scene_specs)
            elif corrected:
                passages.append(corrected)
                specs.append({"kind": "ordinary", "title": "수학 설명"})
        return "\n".join(passages), notes, (passages, specs)
    for planner, note in STRUCTURED_PLANNERS:
        plan = planner(script, title=title) if planner is statistics_plan else planner(script)
        if plan:
            text, passages, specs = plan
            return text, [note], (passages, specs)
    try:
        validate_text(script)
        return script, [], None
    except MathVerificationError:
        pass
    proof = pythagorean_repair(script)
    if proof:
        text, passages, specs = proof
        return text, ["피타고라스 증명 · 직각변, 배치, 넓이와 일반식을 다시 계산해 검증된 구성으로 바꿨습니다."], (passages, specs)

    # Keep line numbers stable and recheck the entire script after each correction pass.
    original = script.splitlines()
    lines = list(original)
    notes = []
    changed = set()
    for _ in range(min(32, max(1, len(lines) + 1))):
        text = "\n".join(lines)
        try:
            validate_text(text)
        except MathVerificationError as error:
            positions = [int(number) - 1 for number in re.findall(r"(?m)^(\d+)번째 줄", str(error))]
            if not positions:
                break
            for i in positions:
                if not 0 <= i < len(lines):
                    continue
                replacement = repair_line(lines[i], lines[:i]) if i not in changed else None
                if replacement and replacement != lines[i]:
                    lines[i] = replacement
                    notes.append(f"{i + 1}번째 줄 · 자동 계산: {original[i]} → {replacement}")
                else:
                    lines[i] = ""
                    notes.append(f"{i + 1}번째 줄 · 확인할 수 없는 주장 생략: {original[i]}")
                changed.add(i)
        else:
            return text.strip(), notes, None
    return "", notes + ["자동 확인 범위를 벗어난 수학 주장은 영상에서 제외했습니다."], None
