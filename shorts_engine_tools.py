"""Independent numerical checks and export of verified construction commands."""

import math

from shorts_math import GEOMETRY_POINTS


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
    vertices = [(Rational(str(x)), Rational(str(y))) for x, y in GEOMETRY_POINTS[shape]]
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
