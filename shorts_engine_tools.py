"""Independent numerical checks and export of verified construction commands."""

import math
import re

from shorts_math import GEOMETRY_POINTS, geometry_points_for, latex_plain


def render_engines(spec, preference):
    """Prefer the renderer that fits the visual, while preserving explicit preferences."""
    kind = spec["kind"]
    if preference == "기본 벡터" or kind == "monte-carlo-pi":
        return ()
    if kind == "statistics":
        return ("manim", "matplotlib") if preference == "Manim 우선" else ("matplotlib", "manim")
    if kind == "curve":
        manual = {"Manim 우선": "manim", "Matplotlib 우선": "matplotlib", "Plotly 우선": "plotly"}
        order = ("matplotlib", "plotly", "manim") if len(spec["segments"]) > 1 else ("matplotlib", "manim", "plotly")
        first = manual.get(preference, order[0])
        return (first, *(engine for engine in order if engine != first))
    if kind == "formula":
        return ("matplotlib", "manim") if preference == "Matplotlib 우선" else ("manim", "matplotlib")
    return ("manim",)


def solved_equation(spec):
    """Build only equivalent algebra steps and check their full real solution sets."""
    if spec["kind"] != "formula" or len(spec["lines"]) != 1:
        return spec
    from shorts_verify import MathVerificationError, equation_solution, math_package, parse_exact

    raw = (spec.get("latex_lines") or spec["lines"])[0]
    left, sep, right = raw.partition("=")
    if not sep or "=" in right:
        return spec
    try:
        solution = equation_solution(left, right, "=")
        if solution is None:
            return spec
        variable, roots = solution
        sp = math_package()
        a, a_exclusions = parse_exact(left)
        b, b_exclusions = parse_exact(right)
        polynomial = (a - b).as_poly(variable)
        if a_exclusions or b_exclusions or polynomial is None or polynomial.degree() != 1:
            return spec
        if not isinstance(roots, sp.FiniteSet) or len(roots) != 1:
            return spec
        coefficient, offset = polynomial.all_coeffs()
        result = next(iter(roots))
        initial = (sp.latex(a), sp.latex(b))
        reduced = (sp.latex(coefficient * variable), sp.latex(-offset))
        steps = [(initial, "", ())]
        constant = a.subs(variable, 0)
        if b.is_number and sp.expand(a - coefficient * variable - constant) == 0 and constant:
            sign = "-" if constant > 0 else "+"
            operation = f"{sign} {sp.latex(abs(constant))}"
            pieces = (initial[0], operation, "=", initial[1], operation)
            steps.append(((f"{initial[0]} {operation}", f"{initial[1]} {operation}"),
                          f"양변에서 {abs(constant)} 빼기" if sign == "-" else f"양변에 {abs(constant)} 더하기", pieces))
        steps.append((reduced, "", ()))
        if coefficient != 1:
            divisor = sp.latex(coefficient)
            shown_divisor = divisor if coefficient.is_Integer and coefficient > 0 else f"({divisor})"
            pieces = (reduced[0], rf"\div {shown_divisor}", "=", reduced[1], rf"\div {shown_divisor}")
            steps.append(((rf"\frac{{{reduced[0]}}}{{{divisor}}}", rf"\frac{{{reduced[1]}}}{{{divisor}}}"),
                          "양변을 같은 수로 나누기", pieces))
        steps.append(((str(variable), sp.latex(result)), "", ()))
        equations, displays, headings, emphasis = [], [], [], []
        for (lhs, rhs), heading, pieces in steps:
            equation_solution(lhs, rhs, "=", solution)
            tex = f"{lhs} = {rhs}"
            if tex not in equations:
                equations.append(tex)
                displays.append(latex_plain(" ".join(pieces) if pieces else tex).replace(" / ", " ÷ ") if pieces else latex_plain(tex))
                headings.append(heading)
                emphasis.append(pieces)
        return {**spec, "title": "일차방정식 풀기", "lines": displays, "latex_lines": equations,
                "headings": headings, "operation_pieces": emphasis}
    except MathVerificationError:
        return spec


def rsa_visual(text, context):
    """A bounded educational RSA example with actual key and residue calculations."""
    if not re.search(r"(?<![A-Za-z])RSA(?![A-Za-z])", text + " " + context, re.IGNORECASE):
        return None
    if not re.search(r"공개\s*키|비밀\s*키|복호화|암호화|소인수분해|두\s*소수|소수\s*두", text):
        return None
    from shorts_verify import MathVerificationError, math_package

    sp = math_package()
    p, q, e, message = 5, 11, 3, 7
    n = p * q
    phi = (p - 1) * (q - 1)
    d = int(sp.mod_inverse(e, phi))
    encrypted = pow(message, e, n)
    plain = pow(encrypted, d, n)
    if (sp.factorint(n) != {p: 1, q: 1} or sp.totient(n) != phi or (e * d) % phi != 1
            or plain != message or any(pow(pow(m, e, n), d, n) != m for m in range(n))):
        raise MathVerificationError("RSA 예제의 키 또는 모듈러 연산을 검증하지 못했습니다.")
    rows = [
        ("두 소수의 곱", f"{p} × {q} = {n}", fr"{p}\times {q}={n}"),
        ("공개 지수와 비밀 지수", f"{e} × {d} ≡ 1 (mod {phi})", fr"{e}\times {d}\equiv 1\ (\mathrm{{mod}}\ {phi})"),
        ("공개키로 암호화", f"{message}³ ≡ {encrypted} (mod {n})", fr"{message}^{{{e}}}\equiv {encrypted}\ (\mathrm{{mod}}\ {n})"),
        ("비밀키로 복호화", f"{encrypted}^{d} ≡ {plain} (mod {n})", fr"{encrypted}^{{{d}}}\equiv {plain}\ (\mathrm{{mod}}\ {n})"),
    ]
    return {"kind": "formula", "title": "RSA 계산 예제", "topic": "rsa",
            "headings": [heading for heading, _, _ in rows],
            "lines": [line for _, line, _ in rows], "latex_lines": [tex for _, _, tex in rows]}


def check_numerical_curve(expression, variable, segments):
    try:
        import numpy as np
        from sympy import lambdify
    except ImportError:
        return ()
    evaluate = lambdify(variable, expression, modules="numpy")
    checked = ["NumPy"]
    try:
        from scipy.optimize import brentq
    except ImportError:
        brentq = None
    for segment in segments:
        values = np.asarray(segment, dtype=float)
        with np.errstate(all="ignore"):
            expected = np.broadcast_to(np.asarray(evaluate(values[:, 0]), dtype=float), values[:, 1].shape)
        if not np.isfinite(expected).all() or not np.allclose(expected, values[:, 1], rtol=2e-8, atol=2e-8):
            raise ValueError("NumPy로 다시 계산한 함수값이 영상의 점과 다릅니다.")
        if brentq is None:
            continue
        for i in np.flatnonzero(np.signbit(expected[1:]) != np.signbit(expected[:-1])):
            left, right = values[i, 0], values[i + 1, 0]
            if expected[i] == 0 or expected[i + 1] == 0:
                continue
            root = brentq(evaluate, left, right, xtol=1e-13)
            residual = expression.subs(variable, root).evalf()
            if not residual.is_real or not math.isclose(float(residual), 0, abs_tol=1e-7):
                raise ValueError("SciPy가 찾은 교점이 원래 함수식의 영점과 일치하지 않습니다.")
            if "SciPy" not in checked:
                checked.append("SciPy")
    return tuple(checked)


def geogebra_commands(spec):
    # The import is deliberately local. This module also supplies verifier helpers.
    from shorts_verify import parse_exact, validate_visual
    from sympy import Rational
    from sympy.printing.str import StrPrinter

    validate_visual(spec)

    class GeoGebraPrinter(StrPrinter):
        def _print_log(self, expr):
            return f"ln({self._print(expr.args[0])})"

        def _print_Abs(self, expr):
            return f"abs({self._print(expr.args[0])})"

        def _print_Exp1(self, _expr):
            return "e"

    if spec["kind"] == "curve":
        right = (spec.get("latex") or spec["formula"]).partition("=")[2]
        expression, exclusions = parse_exact(right)
        printer = GeoGebraPrinter()
        target = printer.doprint(expression).replace("**", "^")
        for denominator in exclusions:
            condition = printer.doprint(denominator).replace("**", "^")
            target = f"If(({condition}) != 0, {target})"
        return [f"f(x) = {target}"]
    if spec["kind"] != "geometry":
        raise ValueError("GeoGebra 명령은 검증한 함수 그래프와 기하 도형에서 복사할 수 있습니다.")
    measurements = spec.get("measurements", {})
    shape = spec["shape"]
    if shape == "circle":
        return ["O = (0, 0)", f"c = Circle(O, {measurements.get('반지름', '1')})"]
    model = geometry_points_for(spec) if spec.get("square") else GEOMETRY_POINTS[shape]
    vertices = [(Rational(str(x)), Rational(str(y))) for x, y in model]
    names = ("가로", "세로") if shape == "rectangle" else ("밑변", "높이")
    if all(name in measurements for name in names):
        start_x, start_y = min(x for x, y in vertices), min(y for x, y in vertices)
        width, height = (Rational(measurements[name]) for name in names)
        span_x, span_y = max(x for x, _ in vertices) - start_x, max(y for _, y in vertices) - start_y
        vertices = [((x - start_x) / span_x * width, (y - start_y) / span_y * height) for x, y in vertices]
    labels = "ABCD"[:len(vertices)]
    lines = [f"{label} = ({x}, {y})" for label, (x, y) in zip(labels, vertices)]
    lines.append("p = Polygon(" + ", ".join(labels) + ")")
    if shape == "right":
        lines.append("Angle(B, A, C)")
    return lines
