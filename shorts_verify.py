"""Conservative, local math checks before either preview or export."""

import ast
from functools import lru_cache
import math
import re
import unicodedata

from shorts_math import GEOMETRY_POINTS, LATEX_BLOCK, geometry_points_for, latex_lines, latex_plain, math_visual
from shorts_engine_tools import check_numerical_curve


class MathVerificationError(ValueError):
    pass


TOKEN = r"(?:sqrt|sin|cos|tan|ln|log|exp|abs|pi|[0-9A-DChKnNPRSavbcdhkmnprstuvwxyezπ∞²³⁰¹⁴⁵⁶⁷⁸⁹.+−\-*/×÷^{}()])"
EQUATION = re.compile(rf"(?<![A-Za-z0-9_])({TOKEN}(?:\s*{TOKEN})*)\s*([=≤≥≠<>])\s*({TOKEN}(?:\s*{TOKEN})*)")
ARITHMETIC = re.compile(
    r"(-?\d+(?:\.\d+)?)(?:과|와|에|에서|를|을)\s*(-?\d+(?:\.\d+)?)(?:을|를|으로|로)?\s*"
    r"(곱하면|더하면|나누면|빼면|곱한 값은|더한 값은|나눈 값은|뺀 값은)\s*(-?\d+(?:\.\d+)?)")
GEOMETRY = {
    "right": ("a² + b² = c²",),
    "circle": ("A = πr²", "C = 2πr", "d = 2r"),
    "rectangle": ("A = w × h",),
    "triangle": ("A = bh / 2",),
}
SIGNS = {"곱": "*", "더": "+", "나": "/", "빼": "-", "뺀": "-"}


def fail(reason):
    raise MathVerificationError(reason)


def math_package():
    try:
        import sympy
    except ImportError:
        fail("수학 검증에 필요한 SymPy를 찾지 못했습니다. Start-Shorts.cmd로 다시 실행해 주세요.")
    return sympy


def normalize(text):
    powers = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
    text = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+", lambda m: "^(" + m[0].translate(powers) + ")", text)
    text = latex_plain(text, numeric=True) if "\\" in text else text
    text = unicodedata.normalize("NFKC", text).translate(str.maketrans({"−": "-", "×": "*",
                                                                      "÷": "/", "π": "p"}))
    text = re.sub(r"\s+", "", text).replace("pi", "p").replace("^", "**").replace("{", "(").replace("}", ")")
    text = re.sub(r"(?<![A-Za-z])([a-dhknru-wxyz]{2,4})(?![A-Za-z(])", lambda m: "*".join(m[0]), text)
    text = re.sub(r"(?<=\d)(?=[A-Za-z(])|(?<=\))(?=[(0-9A-Za-z])", "*", text)
    return text.strip(".")


@lru_cache(maxsize=512)
def parse_exact(source):
    sp = math_package()
    text = normalize(source)
    if not text or len(text) > 150:
        fail(f"검증 가능한 수식 범위를 벗어났습니다: {source}")
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError):
        fail(f"수식의 뜻을 해석할 수 없습니다: {source}")
    if sum(1 for _ in ast.walk(tree)) > 60:
        fail(f"수식이 너무 복잡해 정확히 검증할 수 없습니다: {source}")
    exclusions = []

    def node_value(node):
        if isinstance(node, ast.Constant) and type(node.value) in {int, float}:
            literal = ast.get_source_segment(text, node)
            if not literal or not re.fullmatch(r"\d{1,14}(?:\.\d{1,12})?|\.\d{1,12}", literal):
                fail(f"지원하지 않는 수 표현입니다: {source}")
            return sp.Rational(literal)
        if isinstance(node, ast.Name):
            if node.id in {"p", "e"}:
                return sp.pi if node.id == "p" else sp.E
            if re.fullmatch(r"[A-Da-dhknru-wxyz]", node.id):
                return sp.Symbol(node.id, real=True)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = node_value(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp):
            a, b = node_value(node.left), node_value(node.right)
            if isinstance(node.op, ast.Add):
                return sp.Add(a, b, evaluate=False)
            if isinstance(node.op, ast.Sub):
                return sp.Add(a, -b, evaluate=False)
            if isinstance(node.op, ast.Mult):
                return sp.Mul(a, b, evaluate=False)
            if isinstance(node.op, ast.Div):
                exclusions.append(b)
                return sp.Mul(a, sp.Pow(b, -1, evaluate=False), evaluate=False)
            if isinstance(node.op, ast.Pow) and b.is_Rational and abs(b) <= 12:
                if b < 0:
                    exclusions.append(a)
                return sp.Pow(a, b, evaluate=False)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) == 1 and not node.keywords:
            handlers = {"sqrt": sp.sqrt, "cos": sp.cos, "sin": sp.sin, "tan": sp.tan,
                        "ln": sp.log, "log": lambda arg: sp.log(arg, 10), "abs": sp.Abs, "exp": sp.exp}
            if node.func.id in handlers:
                return handlers[node.func.id](node_value(node.args[0]))
        fail(f"이 수식 형식은 자동으로 검증할 수 없습니다: {source}")

    expression = node_value(tree.body)
    if any(sp.simplify(denominator).is_zero for denominator in exclusions):
        fail(f"0으로 나누고 있습니다: {source}")
    if not expression.free_symbols and sp.simplify(expression).is_real is not True:
        fail(f"실수 범위에서 정의되지 않습니다: {source}")
    return expression, tuple(exclusions)


def real_domain(expression, exclusions, variable, bound=None):
    sp = math_package()
    from sympy.calculus.util import continuous_domain
    interval = bound if bound is not None else sp.S.Reals
    try:
        domain = continuous_domain(expression, variable, interval)
        for divisor in exclusions:
            zeros = sp.solveset(divisor, variable, domain=interval)
            if zeros.has(sp.ConditionSet):
                fail("분모가 0이 되는 지점을 확인할 수 없습니다.")
            domain -= zeros
    except (NotImplementedError, TypeError):
        fail("이 수식의 실수 정의역을 확인할 수 없습니다.")
    if domain is sp.S.EmptySet:
        fail("실수 범위에서 식이 정의되는 구간이 없습니다.")
    return domain


def exact_value(left, right):
    sp = math_package()
    a, _ = parse_exact(left)
    b, _ = parse_exact(right)
    if a.free_symbols or b.free_symbols:
        fail(f"수치 계산에 값이 정해지지 않은 문자가 있습니다: {left} = {right}")
    if sp.simplify(a - b).is_zero is not True:
        fail(f"계산이 일치하지 않습니다: {left} = {right}. 계산값은 {sp.simplify(a)}입니다.")


def equation_solution(left, right, relation, expected=None):
    sp = math_package()
    a, da = parse_exact(left)
    b, db = parse_exact(right)
    delta = sp.simplify(a - b)
    variables = a.free_symbols | b.free_symbols
    if not variables:
        test = {"=": delta.is_zero, "<": delta.is_negative, ">": delta.is_positive,
                "≤": delta.is_nonpositive, "≥": delta.is_nonnegative,
                "≠": delta.is_nonzero}[relation]
        if test is not True:
            fail(f"계산이나 비교가 성립하지 않습니다: {left} {relation} {right}. 왼쪽은 {sp.simplify(a)}입니다.")
        return None
    if len(variables) > 1:
        if relation == "=" and delta.is_zero is True and not da and not db:
            return None
        fail(f"변수가 여러 개인 관계는 조건이나 증명을 자동으로 확인할 수 없습니다: {left} {relation} {right}")
    variable = next(iter(variables))
    domain = real_domain(a, da, variable) & real_domain(b, db, variable)
    if relation != "=":
        fail(f"문자가 포함된 부등식은 자동 검증 범위를 벗어납니다: {left} {relation} {right}")
    solved = sp.solveset(delta, variable, domain=domain)
    if solved.has(sp.ConditionSet):
        fail(f"이 방정식의 해를 확정할 수 없습니다: {left} = {right}")
    if expected is not None and expected[0] == variable:
        same = solved == expected[1] or solved.symmetric_difference(expected[1]).is_empty is True
        if not same:
            fail(f"식을 바꾸는 과정에서 해가 달라졌습니다: {left} = {right}. 이전 해 {expected[1]}, 현재 해 {solved}.")
    return None if delta.is_zero is True and domain == sp.S.Reals else (variable, solved)


def integral_value(expression):
    sp = math_package()
    pattern = r"\\int\s*_\{?(-?\d+(?:\.\d+)?)\}?\s*\^\{?(-?\d+(?:\.\d+)?)\}?(.+?)d([a-z])\s*=\s*(.+)"
    match = re.fullmatch(pattern, expression.replace(r"\,", " ").strip())
    if not match:
        fail(f"이 적분의 범위나 결과를 자동으로 검증할 수 없습니다: {expression}")
    low, high = map(sp.Rational, match.groups()[:2])
    integrand, exclusions = parse_exact(match[3].strip())
    variable = sp.Symbol(match[4], real=True)
    if integrand.free_symbols - {variable}:
        fail("적분식에 값이 정해지지 않은 다른 문자가 있습니다.")
    interval = sp.Interval(min(low, high), max(low, high))
    if interval.is_subset(real_domain(integrand, exclusions, variable, interval)) is not True:
        fail("적분 구간에서 분모가 0이 되거나 식이 정의되지 않습니다.")
    polynomial = integrand.as_poly(variable)
    if polynomial is None or polynomial.degree() > 12:
        fail("현재는 다항식의 정적분 값을 자동으로 검증합니다.")
    computed = sp.integrate(polynomial.as_expr(), (variable, low, high))
    actual, _ = parse_exact(match[5])
    if actual.free_symbols or sp.simplify(computed - actual).is_zero is not True:
        fail(f"정적분 값이 일치하지 않습니다. 계산값은 {computed}입니다.")


def check_graph(spec, engines=None):
    sp = math_package()
    expression = (spec.get("latex") or spec["formula"]).partition("=")[2]
    symbolic, exclusions = parse_exact(expression)
    x = sp.Symbol("x", real=True)
    if symbolic.free_symbols - {x}:
        fail("그래프에 값이 정해지지 않은 문자가 있습니다.")
    domain = real_domain(symbolic, exclusions, x, sp.Interval(-3, 3))
    for segment in spec["segments"]:
        previous = None
        for x_value, y_value in segment:
            sample = sp.Rational(round(x_value * 30), 30)
            if domain.contains(sample) is not sp.S.true:
                fail(f"정의되지 않는 지점을 그래프에 넣고 있습니다: x = {sample}")
            if previous is not None and sp.Interval(previous, sample).is_subset(domain) is not True:
                fail("그래프가 정의되지 않는 구간을 가로질러 이어집니다.")
            expected = symbolic.subs(x, sample).evalf()
            if not expected.is_real or not math.isclose(float(expected), y_value, rel_tol=2e-8, abs_tol=2e-8):
                fail(f"그래프의 좌표가 원래 식과 다릅니다: x = {sample}")
            previous = sample
    try:
        checked = check_numerical_curve(symbolic, x, spec["segments"])
    except (ArithmeticError, TypeError, ValueError) as error:
        fail(str(error) or "수치 엔진의 교차 검산을 완료할 수 없습니다.")
    if engines is not None:
        engines.update(checked)
    return symbolic, x


def geometry_claim(text, shape):
    measurements = {key: value for key, value in re.findall(
        r"(반지름|지름|밑변|높이|가로|세로|빗변)(?:의 길이)?(?:은|는|이|가)?\s*(-?\d+(?:\.\d+)?)", text)}
    for key, value in measurements.items():
        if float(value) <= 0:
            fail(f"{key}의 길이는 0보다 커야 합니다.")
    radius = measurements.get("반지름")
    if radius and "지름" in measurements:
        exact_value(f"2*{radius}", measurements["지름"])
    area = re.search(r"넓이(?:는|가|가\s*바로)\s*(-?\d+(?:\.\d+)?(?:\s*π)?)", text)
    perimeter = re.search(r"(?:둘레|원주)(?:는|가)\s*(-?\d+(?:\.\d+)?(?:\s*π)?)", text)
    if area:
        if shape == "circle" and radius:
            exact_value(f"π*{radius}^2", area[1])
        elif shape == "rectangle" and {"가로", "세로"} <= measurements.keys():
            exact_value(f"{measurements['가로']}*{measurements['세로']}", area[1])
        elif shape in {"triangle", "right"} and {"밑변", "높이"} <= measurements.keys():
            exact_value(f"{measurements['밑변']}*{measurements['높이']}/2", area[1])
        else:
            fail("넓이 값을 검증하려면 같은 설명에 도형 이름과 필요한 길이를 써 주세요.")
    if perimeter:
        if shape == "circle" and radius:
            exact_value(f"2*π*{radius}", perimeter[1])
        elif shape == "rectangle" and {"가로", "세로"} <= measurements.keys():
            exact_value(f"2*({measurements['가로']}+{measurements['세로']})", perimeter[1])
        else:
            fail("둘레 값을 검증하려면 같은 설명에 도형 이름과 필요한 길이를 써 주세요.")
    if shape == "right" and {"밑변", "높이", "빗변"} <= measurements.keys():
        exact_value(f"{measurements['밑변']}^2+{measurements['높이']}^2", f"{measurements['빗변']}^2")
    return bool(measurements or area or perimeter)


def math_sensitive(text):
    return bool(re.search(r"[=≤≥≠∫∑]|\\(?:frac|int|sqrt|sum)|수식|방정식|정의역|치역|그래프|"
                          r"곱하면|더하면|빼면|나누면|빗변|반지름|삼각형|소인수|피타고라스|소수는|짝수|홀수|"
                          r"미분|적분|증명|각의 합|[a-z][\^²³]", text, re.IGNORECASE))


def graph_definition(left, right):
    if normalize(left) not in {"y", "f(x)"}:
        return None
    sp = math_package()
    expression, exclusions = parse_exact(right)
    variable = sp.Symbol("x", real=True)
    if expression.free_symbols - {variable}:
        fail(f"함수에 x 이외의 값이 정해지지 않은 문자가 있습니다: {right}")
    real_domain(expression, exclusions, variable)
    return expression, variable, exclusions


def verify_formula(left, right, relation, context, state, statement=""):
    if relation == "=" and normalize(left) in {"y", "f(x)"}:
        state["graph"] = graph_definition(left, right)
        return
    shape = state.get("geometry")
    canonical = normalize(left) + "=" + normalize(right)
    if r"\pm" in context and ((normalize(left) == "a" and relation == "≠" and normalize(right) == "0")
                              or (normalize(left) in {"b**(2)-4*a*c", "b**2-4*a*c"}
                                  and relation in {">", "≥"} and normalize(right) == "0")):
        return
    for approved in GEOMETRY.get(shape, ()):
        lhs, _, rhs = approved.partition("=")
        accepted = {normalize(lhs) + "=" + normalize(rhs), normalize(rhs) + "=" + normalize(lhs)}
        if relation == "=" and canonical in accepted:
            return
    if state.get("parity") and relation == "=" and canonical == "n=2*k":
        return
    if state.get("parity") and relation == "=" and canonical in {"n**(2)=4*k**(2)", "n**2=4*k**2"}:
        sp = math_package()
        n, k = [sp.Symbol(key, real=True) for key in ("n", "k")]
        left_expr, _ = parse_exact(left)
        right_expr, _ = parse_exact(right)
        if sp.simplify(left_expr.subs(n, 2 * k) - right_expr).is_zero is True:
            return
    if relation == "=" and normalize(left).lower() in {"re(s)", "res"} and normalize(right) == "1/2" and "리만" in context:
        return
    solution = equation_solution(left, right, relation, state.get("solution"))
    if solution:
        if re.search(r"항상|모든\s*실수|항등식", statement) and solution[1] != math_package().S.Reals:
            fail(f"이 등식은 모든 실수에서 성립하지 않습니다: {left} = {right}")
        if solution[1] is math_package().S.EmptySet and re.search(r"해는|정답은|답은", context):
            fail(f"제시한 식은 실수 해를 갖지 않습니다: {left} = {right}")
        state["solution"] = solution


def quadratic_roots(expression, context):
    compact = re.sub(r"\s+", "", expression)
    if compact != r"x=\frac{-b\pm\sqrt{b^2-4ac}}{2a}":
        fail("±로 두 해를 나타내는 이 식은 자동으로 검증할 수 없습니다.")
    words = re.sub(r"\s+", "", context).replace(r"\neq", "≠").replace(r"\ne", "≠").replace(r"\geq", "≥").replace(r"\ge", "≥")
    nonzero = "a≠0" in words or bool(re.search(r"a(?:는|가)0(?:이|과)아니", words))
    discriminant = bool(re.search(r"b\^\{?2\}?[-−]4ac≥0|b²[-−]4ac≥0|판별식.*0이상", words))
    if not nonzero or not discriminant:
        fail("실수 범위의 근의 공식에는 a ≠ 0 및 b² − 4ac ≥ 0 조건을 함께 써 주세요.")
    sp = math_package()
    a, b, c = (sp.Symbol(name, real=True) for name in "abc")
    for sign in (-1, 1):
        root = (-b + sign * sp.sqrt(b * b - 4 * a * c)) / (2 * a)
        if sp.simplify(a * root * root + b * root + c).is_zero is not True:
            fail("제시한 근이 이차방정식을 만족하지 않습니다.")


def validate_text(text, *, context=None):
    context = context or text
    parity_context = bool(re.search(r"n은\s*짝수", context) and re.search(r"n\s*=\s*2\s*k", context)
                          and re.search(r"k는\s*정수|정수\s*k", context))
    state = {"solution": None, "graph": None, "geometry": None, "parity": parity_context}
    checked = 0
    errors = []
    text = LATEX_BLOCK.sub(lambda m: " ".join(m[0].split()), text)
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            checked += check_line(line, context, state)
        except MathVerificationError as error:
            errors.append(f"{line_number}번째 줄 · {str(error)}")
        except (ArithmeticError, ValueError, NotImplementedError, TypeError) as error:
            errors.append(f"{line_number}번째 줄 · 수학적 타당성을 확정할 수 없습니다 ({type(error).__name__}).")
        if len(errors) >= 8:
            break
    if errors:
        fail("\n".join(errors))
    return checked


def check_line(line, context, state):
    if re.search(r"새로운 예|다른 예|별개의|다음 예(?:제|시)", line):
        state["solution"] = None
    count = 0
    visual = math_visual(line)
    if re.search(r"피타고라스|직각\s*삼각형", line):
        state["geometry"] = "right"
    elif "직사각형" in line:
        state["geometry"] = "rectangle"
    elif "삼각형" in line:
        state["geometry"] = "triangle"
    elif re.search(r"(?:^|\s)원(?:의|은|에서)|반지름|원주율", line):
        state["geometry"] = "circle"
    if geometry_claim(line, state.get("geometry")):
        count += 1
    angle = re.search(r"(?:세\s*각|내각)의?\s*합(?:은|이)\s*(\d+(?:\.\d+)?)\s*도", line)
    if angle and state["geometry"] in {"right", "triangle"}:
        exact_value("180", angle[1])
        count += 1
    if re.search(r"소수는.*1과.*자기\s*자신.*자연수", line) and not re.search(
            r"1보다\s*큰|1을\s*제외|약수가\s*(?:정확히\s*)?두\s*개|(?:두|2)\s*개뿐", line):
        fail("소수의 정의에는 1이 제외되어야 합니다. ‘1보다 큰 자연수’라고 써 주세요.")
    if re.search(r"리만\s*가설.*(?:완전히\s*증명|증명되었|증명이\s*완료)", line):
        fail("리만 가설을 증명된 정리로 표시할 수 없습니다.")
    if re.search(r"n(?:²|\s*\^\s*2)(?:은|는|도|이|가)?\s*홀수(?:이다|입니다|가 됩니다)", line) and "짝수" in context:
        fail("짝수 n의 제곱은 짝수입니다.")
    if (not state["parity"] and re.search(r"증명합니다|증명해|가정합니다|전제", line)
            and re.search(r"따라서|그러므로|결론", context)):
        fail("이 자연어 증명의 논리적 타당성을 자동으로 검증할 수 없습니다.")
    for match in ARITHMETIC.finditer(line):
        left, right, operator, result = match.groups()
        exact_value(f"{left}{SIGNS[operator[0]]}({right})", result)
        count += 1
    for match in re.finditer(r"(-?\d+(?:\.\d+)?)\s*(?:의\s*)?(제곱|세제곱)(?:은|는|이|가)\s*(-?\d+(?:\.\d+)?)", line):
        number, power, result = match.groups()
        exact_value(f"({number})^{2 if power == '제곱' else 3}", result)
        count += 1
    for match in re.finditer(r"(-?\d+(?:\.\d+)?)\s*(곱하기|더하기|나누기|빼기)\s*(-?\d+(?:\.\d+)?)"
                             r"(?:은|는|이|가)\s*(-?\d+(?:\.\d+)?)", line):
        left, operator, right, result = match.groups()
        exact_value(f"{left}{SIGNS[operator[0]]}({right})", result)
        count += 1
    for match in re.finditer(r"원주율(?:은|이)\s*(약\s*)?(\d+(?:\.\d+)?)", line):
        approximate, value = match.groups()
        if approximate:
            sp = math_package()
            digits = len(value.partition(".")[2])
            if (abs(sp.pi - sp.Rational(value)) <= sp.Rational(1, 2 * (10 ** digits))) is not sp.S.true:
                fail(f"원주율의 근삿값이 표시한 자릿수에서 맞지 않습니다: {value}")
        else:
            exact_value("π", value)
        count += 1
    explicit = latex_lines(line)
    for expression in explicit:
        if expression.startswith(r"\int"):
            integral_value(expression)
        elif r"\pm" in expression:
            quadratic_roots(expression, context)
        elif re.search(r"\\(?:sum|prod|lim|oint|partial)(?![A-Za-z])", expression):
            fail(f"이 합·극한·미분식은 현재 자동으로 검증할 수 없습니다: {expression}")
        elif any(sign in expression for sign in ("=", "<", ">", "≤", "≥", "≠", r"\le", r"\ge", r"\ne")):
            normalized = (expression.replace(r"\leq", "≤").replace(r"\geq", "≥").replace(r"\neq", "≠")
                          .replace(r"\le", "≤").replace(r"\ge", "≥").replace(r"\ne", "≠"))
            parts = re.split(r"([=≤≥≠<>])", normalized)
            for index in range(0, len(parts) - 2, 2):
                verify_formula(parts[index], parts[index + 2], parts[index + 1], context, state, line)
        else:
            parse_exact(expression)
        count += 1
    plain = LATEX_BLOCK.sub(" ", line) if explicit else line
    if explicit and plain == line and "\\" in line:
        plain = ""
    if visual and visual["kind"] == "curve":
        expression = (visual.get("latex") or visual["formula"]).partition("=")[2]
        state["graph"] = graph_definition("y", expression)
        count += 1
        plain = re.sub(r"(?:\by|f\s*\(x\))\s*=\s*[0-9A-Za-zπ().^²³+−*/×÷\- ]+", " ", plain)
    matches = list(EQUATION.finditer(plain))
    for match in matches:
        left, relation, right = match.groups()
        verify_formula(left.strip(), right.strip(), relation, context, state, line)
        count += 1
    residual = EQUATION.sub(" ", plain)
    if re.search(r"[=≤≥≠∫∑]|\\(?:frac|sqrt|int|sum)", residual):
        fail("일부 수식이나 계산을 해석하지 못했습니다. 복잡한 수식은 $...$로 감싸 주세요.")
    graph = state.get("graph")
    if graph and re.search(r"꼭짓점|그래프|지나는|좌표", line):
        for point in re.finditer(r"\((-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)\)", line):
            sp = math_package()
            expr, variable, exclusions = graph
            x, y = (sp.Rational(value) for value in point.groups())
            if any(sp.simplify(part.subs(variable, x)).is_zero for part in exclusions):
                fail(f"그래프는 그 점에서 정의되지 않습니다: {point[0]}")
            if sp.simplify(expr.subs(variable, x) - y).is_zero is not True:
                fail(f"제시한 점 {point[0]}은 그래프 위에 없습니다.")
            if "꼭짓점" in line:
                if expr.as_poly(variable) is None or expr.as_poly(variable).degree() != 2:
                    fail("꼭짓점은 현재 이차함수에서만 자동으로 확인합니다.")
                if sp.simplify(sp.diff(expr, variable).subs(variable, x)).is_zero is not True:
                    fail(f"제시한 점 {point[0]}은 이차함수의 꼭짓점이 아닙니다.")
            count += 1
    if re.search(r"정의역|치역|점근선|최댓값|최솟값|극댓값|극솟값", line):
        fail("대본에 적힌 정의역·치역·점근선·극값 주장은 현재 자동으로 검증할 수 없습니다.")
    if graph and re.search(r"(?:증가|감소|볼록|오목)(?:합니다|한다|하는|이다|입니다)", line):
        fail("대본에 적힌 증가·감소 또는 볼록성 주장은 현재 자동으로 검증할 수 없습니다.")
    if not count and re.fullmatch(rf"\s*(?:{TOKEN}\s*)+", line) and re.search(r"\d|[x^²³]", line):
        parse_exact(line)
        count += 1
    if not count and (re.search(r"곱하면|더하면|나누면|빼면|곱한 값|계산 결과|넓이는|둘레는|빗변은|제곱은", line)
                      and re.search(r"\d", line)):
        fail("수치 주장을 검증하지 못했습니다. 필요한 값과 결과를 식으로 명시해 주세요.")
    if (not count and state["geometry"] and re.search(
            r"(?:넓이|둘레|지름|빗변|높이|반지름)(?:은|는|이|가).*(?:같습니다|입니다|됩니다|곱|나눕|절반|제곱)", line)):
        known = ((state["geometry"] == "circle" and re.search(
            r"지름(?:은|는).*반지름의\s*(?:두\s*배|2\s*배)|넓이(?:는|가).*반지름의 제곱.*(?:원주율|π).*곱", line))
            or (state["geometry"] == "rectangle" and re.search(
                r"넓이(?:는|가).*가로.*세로.*곱", line)))
        if not known:
            fail("도형의 관계를 자동 확인할 수 없습니다. 관계를 수식으로 명시해 주세요.")
        count += 1
    return count


def validate_visual(spec, engines=None):
    if not spec:
        return 0
    if spec["kind"] == "curve":
        check_graph(spec, engines)
        return 1
    if spec["kind"] == "geometry":
        shape = spec["shape"]
        approved = GEOMETRY.get(shape)
        if not approved or (spec.get("formula") and spec["formula"] not in approved):
            fail("생성한 도형의 공식이 도형 유형에 맞는지 확인할 수 없습니다.")
        measurements = spec.get("measurements", {})
        if measurements:
            geometry_claim(", ".join(f"{name} {value}" for name, value in measurements.items()), shape)
        if shape in GEOMETRY_POINTS:
            sp = math_package()
            points = [sp.Matrix([sp.Rational(str(value)) for value in point]) for point in geometry_points_for(spec)]
            edges = [end - start for start, end in zip(points, [*points[1:], points[0]])]
            if any(edge.dot(edge).is_zero for edge in edges):
                fail("도형의 두 꼭짓점이 겹칩니다.")
            if shape == "rectangle" and any(edges[i].dot(edges[(i + 1) % 4]) != 0 for i in range(4)):
                fail("그려진 직사각형의 변이 직교하지 않습니다.")
            if shape in {"triangle", "right"}:
                a, b = points[1] - points[0], points[2] - points[0]
                if sp.det(sp.Matrix.hstack(a, b)) == 0:
                    fail("삼각형의 꼭짓점이 한 직선 위에 있습니다.")
                if shape == "right" and (a.dot(b) != 0 or (a - b).dot(a - b) != a.dot(a) + b.dot(b)):
                    fail("그려진 직각삼각형의 두 직각 변과 빗변 관계가 성립하지 않습니다.")
            dimensions = ("가로", "세로") if shape == "rectangle" else ("밑변", "높이")
            if all(key in measurements for key in dimensions):
                required = float(measurements[dimensions[0]]) / float(measurements[dimensions[1]])
                actual = float((max(point[0] for point in points) - min(point[0] for point in points))
                               / (max(point[1] for point in points) - min(point[1] for point in points)))
                if not math.isclose(actual, required, rel_tol=1e-12):
                    fail("그려진 도형의 가로와 높이 비가 대본에 적힌 길이와 다릅니다.")
        return 1
    return 0


def verify_same_graph(original, edited):
    sp = math_package()
    previous, x = check_graph(original)
    new, _ = check_graph(edited)
    if sp.simplify(previous - new).is_zero is not True:
        fail("장면에 지정한 그래프의 식이 대본에 적힌 함수와 다릅니다.")
    restrictions = []
    for spec in (original, edited):
        value, exclusions = parse_exact((spec.get("latex") or spec["formula"]).partition("=")[2])
        restrictions.append(real_domain(value, exclusions, x))
    if restrictions[0] != restrictions[1] and restrictions[0].symmetric_difference(restrictions[1]).is_empty is not True:
        fail("수정한 그래프의 정의역이 대본에 적힌 함수와 다릅니다.")


def verify_same_geometry(original, edited):
    if original["shape"] != edited["shape"]:
        fail("수정한 도형의 종류가 대본의 도형과 다릅니다.")
    previous = original.get("measurements", {})
    updated = edited.get("measurements", {})
    for name in previous.keys() & updated.keys():
        try:
            exact_value(previous[name], updated[name])
        except MathVerificationError:
            fail(f"수정한 도형의 {name} 값이 대본의 {previous[name]}과 다릅니다.")
