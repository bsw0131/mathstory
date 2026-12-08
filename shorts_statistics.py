"""Reproducible statistical experiments and independently checked display data."""

from fractions import Fraction
from itertools import accumulate
from bisect import bisect_right
import math
import random
import re
from statistics import median

STAT_COLORS = {"sample": "#63B7F3", "estimate": "#FFAB52", "reference": "#B9E7BE", "previous": "#8E9DB5"}


def validate_statistics_scene(spec):
    """Check the actual series passed to this scene's renderer."""
    xmin, xmax = spec["x"]
    ymin, ymax = spec["y"]
    if not all(map(math.isfinite, (xmin, xmax, ymin, ymax))) or not (xmin < xmax and ymin < ymax):
        raise ValueError("통계 그래프의 축 범위가 올바르지 않습니다.")
    index = spec["stage"]
    stage = spec["stages"][index]
    for series in (stage["points"], *stage.get("series_histograms", ())):
        if not series or any(not math.isfinite(x) or not math.isfinite(y) or x < xmin-1e-9
                             or x > xmax+1e-9 or y < ymin-1e-9 for x, y in series):
            raise ValueError("통계 장면에 유효하지 않은 좌표가 있습니다.")
        if any(a[0] >= b[0] for a, b in zip(series, series[1:])):
            raise ValueError("통계 장면의 가로축 순서가 올바르지 않습니다.")
    if "counts" in stage:
        counts = stage["counts"]
        if len(counts) != len(stage["points"]) or any(a >= b for a,b in zip(counts,counts[1:])):
            raise ValueError("누적 시뮬레이션의 시행 순서가 올바르지 않습니다.")
        for count, (_, value) in zip(counts, stage["points"]):
            if not math.isclose(value, spec["running_totals"][count-1]/count, abs_tol=1e-12):
                raise ValueError("그래프와 누적 계산값이 일치하지 않습니다.")
    if stage.get("sample_example") and stage.get("example_action") == "calculate":
        values = list(map(Fraction, stage["sample_example"]))
        if sum(values) != Fraction(stage["example_total"]):
            raise ValueError("화면 예시의 합계가 표본과 일치하지 않습니다.")


def statistics_hook(spec):
    """Preview computed outcomes without changing the narration or experiment clock."""
    stages = spec["stages"]
    if spec["topic"] == "clt":
        return "한쪽으로 쏠린 값 → 평균을 모으면?", [stages[0]["points"], stages[-1]["points"]]
    if spec["topic"] == "descriptive":
        return "같은 자료, 다른 중심  ·  " + "  /  ".join(stage["caption"] for stage in stages[:2]), []
    if spec["topic"] == "distribution":
        x, _ = max(stages[0]["points"], key=lambda point: point[1])
        return f"그래프가 가장 높은 곳  ·  x ≈ {x:g}", [stages[0]["points"]]
    return "시행을 늘리면?  ·  " + stages[-1]["caption"], [stages[-1]["points"]]


def smooth_progress(value):
    amount = min(1, max(0, value))
    return amount*amount*(3-2*amount)


def statistics_camera(spec, index, phase, animate):
    """Ease into a larger viewport without changing the units or hiding data."""
    if not animate or spec["stages"][index].get("sample_example"):
        return 0
    if index == len(spec["stages"])-1:
        return smooth_progress((phase-.45)/.30)
    if spec["stages"][index].get("explain_shape"):
        return .48 * smooth_progress(phase/.34) * (1-smooth_progress((phase-.73)/.27))
    return 0


def statistics_conclusion(spec):
    topic = spec["topic"]
    if topic == "clt":
        return "원래 분포는 그대로 · 평균의 분포가 달라집니다"
    if topic == "descriptive":
        return "같은 자료도 평균과 중앙값은 다를 수 있습니다"
    if "running_totals" in spec:
        _, points, _, _ = running_frame(spec, len(spec["stages"])-1, 1, False)
        reference = spec["reference"]
        return f"이론값 {reference:.3g}  ·  최종 오차 {abs(points[-1][1]-reference):.3f}"
    x, _ = max(spec["stages"][-1]["points"], key=lambda point: point[1])
    return f"그래프의 최고점  ·  x ≈ {x:g}"


def statistics_motion(spec, index, phase, animate):
    """Choose motion from the verified relationships present in a chart stage."""
    stage = spec["stages"][index]
    if not animate:
        return {"kind": "hold", "progress": 1}
    phase = paced_phase(spec, index, phase)
    action = stage.get("example_action")
    if action == "draw":
        step = min(len(stage["sample_example"]), phase*len(stage["sample_example"])/0.82)
        return {"kind": "collect", "progress": 1 if phase >= .82 else smooth_progress(step % 1)}
    if action == "calculate":
        return {"kind": "combine", "progress": smooth_progress((phase-0.45)/0.35)}
    if "running_totals" in spec:
        return {"kind": "trace", "progress": smooth_progress(phase)}
    if stage.get("reference") is not None:
        return {"kind": "measure", "progress": smooth_progress(phase/0.48)}
    if "series_counts" in stage:
        return {"kind": "accumulate", "progress": smooth_progress(phase)}
    return {"kind": "reveal", "progress": smooth_progress(phase)}

def topic_for(text):
    skewed = re.search(r"한쪽|쏠리|쏠린|치우|꼬리|지수\s*분포", text)
    bell = re.search(r"종\s*모양|정규\s*분포", text)
    standalone_hook = (re.search(r"바뀔|바뀌|될\s*수", text)
                       and not re.search(r"로그|제곱근|박스\s*콕스|정규화\s*변환", text))
    if skewed and bell and (re.search(r"평균", text) or standalone_hook):
        return "clt"
    rules = (
        ("clt", r"중심\s*극한\s*정리|표본\s*평균의\s*분포"),
        ("lln", r"큰\s*수의\s*법칙|대수의\s*법칙|시행.*상대\s*도수"),
        ("distribution", r"이항분포|베르누이\s*분포|정규분포|포아송\s*분포|지수분포|확률\s*분포"),
        ("descriptive", r"기술\s*통계|통계\s*분석|평균.*중앙값|중앙값.*평균|분산.*표준편차"),
        ("monte", r"몬테\s*카를로"),
    )
    return next((name for name, pattern in rules if re.search(pattern, text, re.I)), None)


def samples(seed, count, distribution, p=0.5):
    try:
        import numpy as np
    except ImportError:
        rng = random.Random(seed)
        draws = {"coin": lambda: int(rng.random() < p), "dice": lambda: rng.randint(1, 6),
                 "exponential": lambda: rng.expovariate(1), "uniform": rng.random}
        return [draws[distribution]() for _ in range(count)], "Python"
    rng = np.random.default_rng(seed)
    if distribution == "coin":
        result = rng.binomial(1, p, count)
    elif distribution == "dice":
        result = rng.integers(1, 7, count)
    elif distribution == "exponential":
        result = rng.exponential(1, count)
    else:
        result = rng.random(count)
    return result.tolist(), "NumPy"


def histogram(values, lower, upper, bins):
    width = (upper - lower) / bins
    counts = [0] * bins
    outside = 0
    for value in values:
        if not lower <= value <= upper:
            outside += 1
        else:
            counts[min(bins - 1, int((value - lower) / width))] += 1
    if sum(counts) + outside != len(values):
        raise ArithmeticError("히스토그램 빈도가 표본 수와 일치하지 않습니다.")
    return [(lower + (i + 0.5) * width, count / (len(values) * width))
            for i, count in enumerate(counts)]


def normal_density(x):
    return math.exp(-x*x / 2) / math.sqrt(math.tau)


def probability(text):
    match = re.search(r"(?:앞면\s*확률|성공\s*확률|\bp)\s*(?:은|는|이|가|=)?\s*(0(?:\.\d+)?|1(?:\.0+)?)(?=\s|[,.)]|[가-힣]|$)", text)
    return float(match[1]) if match else 0.5


def parameter(text, name, default, *, positive=False):
    match = re.search(rf"(?:{name})\s*(?:은|는|이|가|=)?\s*(-?\d+(?:\.\d+)?)", text)
    value = float(match[1]) if match else default
    return value if math.isfinite(value) and abs(value) <= 100 and (not positive or value >= 0.01) else default


def running_experiment(text, monte=False):
    dice = "주사위" in text and not monte
    distribution = "uniform" if monte else "dice" if dice else "coin"
    p = probability(text)
    target = 1 / 3 if monte else 3.5 if dice else p
    values, engine = samples(2026, 10_000, distribution, p)
    if monte:
        ys, _ = samples(2027, len(values), "uniform")
        values = [int(y <= x*x) for x, y in zip(values, ys)]
        from sympy import Symbol, integrate, Rational
        x = Symbol("x")
        if integrate(x*x, (x, 0, 1)) != Rational(1, 3):
            raise ArithmeticError("몬테카를로 면적 기준값을 검증하지 못했습니다.")
    totals = list(accumulate(values))
    checkpoints = sorted(set(range(1, 101)) | {round(10 ** (i / 80)) for i in range(160, 321)})
    series = [(math.log10(n), totals[n-1] / n) for n in checkpoints]
    if any(not math.isclose(y, math.fsum(values[:n]) / n, abs_tol=1e-12)
           for n, (_, y) in zip(checkpoints, series)):
        raise ArithmeticError("누적 평균 검산에 실패했습니다.")
    label = "추정한 넓이" if monte else "누적 평균" if dice else "앞면의 상대도수"
    stages = []
    for n in (100, 1000, 10_000):
        estimate = totals[n-1] / n
        stages.append({"points": [point for count, point in zip(checkpoints, series) if count <= n],
                       "counts": [count for count in checkpoints if count <= n], "metric": label,
                       "caption": f"{n:,}회 · {label} {estimate:.3f}"})
    model = ("예를 들어 단위 정사각형에 무작위 점을 찍고, y가 x의 제곱보다 작거나 같은 점의 비율로 넓이를 추정합니다."
             if monte else "공정한 주사위를 굴려 눈의 누적 평균을 계산합니다." if dice else
             f"앞면 확률이 {p:g}인 동전을 독립적으로 던지고 앞면의 상대도수를 계산합니다.")
    limit = "시행 횟수가 많아질수록 평균은 이론값에 가까워집니다. 매 순간 오차가 줄어드는 것은 아닙니다."
    narration = [model + " 먼저 한 번씩 시행하고, 그다음 백 번까지 속도를 높입니다.",
                 f"이어서 천 번까지 늘립니다. 점선은 이론값 {target:.3g}입니다.",
                 "이제 만 번까지 같은 그래프에서 살펴봅니다. " + limit]
    return {"view": "line", "x": [0, 4], "y": [1, 6] if dice else [0, 1],
            "running_totals": totals, "initial_results": values[:4], "trial_kind": distribution,
            "reference": target, "x_ticks": [[0, "1"], [1, "10"], [2, "100"], [3, "1,000"], [4, "10,000"]],
            "axis_label": "시행 횟수 (로그 눈금)", "stages": stages, "engine": engine}, narration


def progressive_count(start, end, phase, animate=True, *, hold=0.12):
    """Hold initial individual changes, then increase the update rate geometrically."""
    if not animate:
        return end
    lower = 0
    if start == 0:
        initial = min(4, end)
        lower = 0.40
        if phase < lower:
            return min(initial, 1 + int(max(0, phase) * initial / lower))
        start = initial
    progress = min(1, max(0, (phase-lower)/(1-hold-lower)))
    return min(end, round(start * (end/start) ** progress))


PACE_OPTIONS = ("표준", "천천히", "빠르게")


def paced_phase(spec, index, phase):
    pace = spec.get("stage_paces", {}).get(str(index), spec.get("pace", "표준"))
    return min(1, max(0, phase)) ** {"천천히": 1.40, "빠르게": 0.72}.get(pace, 1)


def running_frame(spec, stage_index, phase, animate=True):
    """Return the actual cumulative result at an accelerating playback position."""
    stage = spec["stages"][stage_index]
    end = stage["counts"][-1]
    start = spec["stages"][stage_index-1]["counts"][-1] if stage_index else 0
    count = progressive_count(start, end, paced_phase(spec, stage_index, phase), animate,
                              hold=0.17 if stage_index == len(spec["stages"])-1 else 0.005)
    total = spec["running_totals"][count-1]
    value = total / count
    points = [point for n, point in zip(stage["counts"], stage["points"]) if n < count]
    points.append((math.log10(count), value))
    result = ""
    if spec["trial_kind"] == "coin":
        result = ("앞면" if spec["initial_results"][count-1] else "뒷면") if count <= 4 else ""
        label = f"{count:,}회 · 앞면 {total:,}회 ({value:.1%})"
    else:
        label = f'{count:,}회 · {stage["metric"]} {value:.3f}'
        if count <= 4:
            trial = spec["initial_results"][count-1]
            result = f"{trial}눈" if spec["trial_kind"] == "dice" else ("곡선 아래" if trial else "곡선 위")
    return count, points, label, result


def chart_frame(spec, index, phase, animate=True):
    """Use observed histogram checkpoints or reveal verified values without interpolation."""
    stage = spec["stages"][index]
    phase = paced_phase(spec, index, phase)
    if stage.get("spread_models"):
        models = stage["spread_models"]
        i = min(len(models)-1, int(phase*len(models))) if animate else len(models)-1
        model = models[i]
        return model["points"], f'n = {model["n"]}  ·  표본평균의 표준편차 ≈ {model["sd"]:.3f}'
    if stage.get("show_immediately"):
        return stage["points"], stage["caption"]
    if "series_counts" in stage:
        sizes = stage["series_counts"]
        desired = progressive_count(0, sizes[-1], phase, animate)
        slot = max(0, bisect_right(sizes, desired)-1)
        points = stage["series_histograms"][slot] if sizes[slot] >= 12 else []
        return points, f'{stage["sample_label"]} 고정  ·  N = {sizes[slot]:,}회'
    points = stage["points"]
    count = progressive_count(len(points) if index else 0, len(points), phase, animate)
    return points[:count], stage["caption"]


def previous_histogram(spec, index, phase, animate=True):
    """Keep the previous sample histogram visible while the next sample accumulates."""
    if not animate or index == 0 or "series_counts" not in spec["stages"][index]:
        return (), 0
    stage = spec["stages"][index]
    count = progressive_count(0, stage["series_counts"][-1], paced_phase(spec, index, phase))
    if count >= 120:
        return (), 0
    prior = spec["stages"][index-1]
    if prior.get("spread_axis"):
        prior = spec["stages"][index-2]
    return prior["points"], 0.48 * (1 - max(0, count-12)/108)


def sample_example_frame(stage, phase, animate=True):
    values = stage.get("sample_example", [])
    if not values:
        return (), ""
    if stage.get("example_action") == "draw":
        count = min(len(values), 1 + int(phase*len(values)/0.82)) if animate else len(values)
        return values[:count], f"뽑은 값 {count}/{len(values)}개"
    if animate and phase < 0.45:
        return values, f'다섯 값을 더하면 약 {stage["example_total"]}'
    return values, f'{stage["example_total"]} ÷ {len(values)}  ≈  {stage["example_mean"]}'


def clt_experiment():
    stages, narration = [], []
    for n in (1, 5, 30):
        values, engine = samples(2026 + n, n * 2000, "exponential")
        standardized = [(math.fsum(values[i:i+n]) / n - 1) * math.sqrt(n)
                        for i in range(0, len(values), n)]
        counts = sorted(set(range(1, 31)) | {round(2000 ** (i/100)) for i in range(40, 101)})
        graphs = [histogram(standardized[:count], -4, 4, 32) for count in counts]
        if n == 5:
            example = values[:n]
            average = math.fsum(example) / n
            if not math.isclose((average-1)*math.sqrt(n), standardized[0], abs_tol=1e-12):
                raise ArithmeticError("시각화할 다섯 표본의 평균이 시뮬레이션과 다릅니다.")
            shown = [f"{value:.2f}" for value in example]
            total = sum(map(Fraction, shown))
            if not math.isclose(float(total)/n, average, abs_tol=0.005):
                raise ArithmeticError("화면에 표시한 반올림 값이 표본평균과 맞지 않습니다.")
            sample_stage = {"points": stages[-1]["points"], "caption": "",
                            "sample_example": shown, "sample_x": [value-1 for value in example],
                            "example_total": f"{float(total):.2f}", "example_mean": f"{average:.2f}",
                            "show_immediately": True, "show_reference": False, "raw_axis": True}
            stages.extend(({**sample_stage, "example_action": "draw"},
                           {**sample_stage, "example_action": "calculate"}))
            narration.extend((
                "막대 자체를 평균 내는 대신, 이 분포에서 숫자를 뽑습니다. 아래 점이 하나 찍힐 때마다, 뽑은 숫자 하나가 위에 나타납니다. 이렇게 다섯 개를 뽑습니다.",
                "이제 숫자 다섯 개를 더합니다. 그 합을 숫자의 개수인 5로 나누면, 평균 하나가 나옵니다. 화면의 숫자는 소수 둘째 자리까지 표시했습니다.",
            ))
        stages.append({"points": graphs[-1], "series_counts": counts, "series_histograms": graphs,
                       "sample_label": f"n = {n}", "initial_observations": standardized[:12],
                       "caption": f"표본 크기 {n} · 표본평균 2,000개"})
        narration.append(
            f"평균과 표준편차가 모두 1인 지수분포에서 크기 {n}인 표본을 이천 번 뽑습니다. "
            + ("표준화한 표본평균의 분포를 그립니다." if n == 1 else
               "표본평균을 표준화하면 표본 크기가 커질수록 표준정규분포에 가까워집니다."))
    curve = [(i / 20, normal_density(i / 20)) for i in range(-80, 81)]
    peak = max(y for stage in stages if "series_counts" in stage
               for count, graph in zip(stage["series_counts"], stage["series_histograms"])
               if count >= 12 for _, y in graph)
    original_points = stages[0]["points"]
    stages[0] = {"points": original_points, "caption": "오른쪽 꼬리가 긴 분포",
                 "show_immediately": True, "show_reference": False, "raw_axis": True, "explain_shape": True}
    narration[0] = ("가로축은 뽑힌 숫자입니다. 왼쪽 막대가 높은 건 작은 숫자가 자주 나온다는 뜻입니다. "
                    "오른쪽으로 낮은 막대가 길게 이어지는 건 큰 숫자가 드물게 나오기 때문입니다.")
    narration[-2] = ("이 과정을 반복합니다. 다섯 개를 뽑을 때마다 평균 하나씩 기록하면 새로운 그래프가 생깁니다. "
                     "한 번에 뽑는 수는 다섯 개로 고정합니다. 반복 횟수만 늘리면 히스토그램의 모양이 더 또렷해집니다.")
    narration[-1] = ("이번에는 한 번에 서른 개를 뽑습니다. 반복해서 구한 평균들의 그래프가 종 모양에 더 가까워집니다. "
                     "처음 뽑은 숫자의 분포는 그대로입니다.")
    models = []
    for n in range(5, 31):
        # An average of n independent Exp(1) variables is Gamma(shape=n, rate=n).
        points = [(0, 0)]
        points.extend((x, math.exp(n*math.log(n)+(n-1)*math.log(x)-n*x-math.lgamma(n)))
                      for x in (i/80 for i in range(1, 193)))
        models.append({"n": n, "sd": 1/math.sqrt(n), "points": points})
    try:
        from scipy.stats import gamma
    except ImportError:
        pass
    else:
        for model in models:
            n = model["n"]
            distribution = gamma(n, scale=1/n)
            if not (math.isclose(distribution.mean(), 1) and math.isclose(distribution.var(), 1/n)
                    and all(math.isclose(y, float(distribution.pdf(x)), abs_tol=1e-10)
                            for x, y in model["points"])):
                raise ArithmeticError("표본평균의 이론 분포 검산에 실패했습니다.")
    stages.insert(-1, {"points": models[0]["points"], "spread_models": models, "caption": "한 번에 뽑는 수 n",
                       "spread_range": [[0, 2.4], [0, 2.6]],
                       "spread_axis": True, "show_immediately": True, "show_reference": False})
    root_five = math.sqrt(5)
    stages[-3]["reference_curve"] = [((x-1)*root_five, y/root_five) for x,y in models[0]["points"]]
    stages[-3]["reference_name"] = "n = 5의 이론 분포"
    narration.insert(-1, "이제 한 번에 뽑는 수, 즉 표본 크기 n을 다섯에서 서른으로 늘립니다. "
                    "같은 가로 눈금에서 보니 평균들이 1 근처로 더 모여, 분포가 좁아집니다.")
    return {"view": "bars", "x": [-4, 4], "y": [0, max(1.2, peak*1.07)], "curve": curve,
            "axis_label": "표준화한 표본평균", "stages": stages, "engine": engine}, narration


def distribution_experiment(text):
    p = probability(text)
    if "정규분포" in text:
        mu = parameter(text, "평균|μ", 0)
        sigma = parameter(text, "표준편차|σ", 1, positive=True)
        name = "표준정규분포" if mu == 0 and sigma == 1 else f"정규분포 (평균 {mu:g}, 표준편차 {sigma:g})"
        xbounds, view = [mu-4*sigma, mu+4*sigma], "line"
        points = [(mu+sigma*i/20, normal_density(i/20)/sigma) for i in range(-80, 81)]
        checker = "norm"
    elif "지수분포" in text:
        rate = parameter(text, "발생률|비율 모수|λ", 1, positive=True)
        name, xbounds, view = f"지수분포 (발생률 {rate:g})", [0, 6/rate], "line"
        points = [(i/(20*rate), rate*math.exp(-i/20)) for i in range(121)]
        checker = "expon"
    elif "포아송" in text:
        rate = parameter(text, "평균|발생률|λ", 3, positive=True)
        upper = math.ceil(rate + 5*math.sqrt(rate))
        name, xbounds, view = f"포아송분포 (평균 {rate:g})", [-0.5, upper+0.5], "bars"
        points = [(i, math.exp(-rate+i*math.log(rate)-math.lgamma(i+1))) for i in range(upper+1)]
        checker = "poisson"
    else:
        n = 1 if "베르누이" in text else 10
        count = re.search(r"(?:\bn\s*=\s*|시행\s*횟수\s*(?:는|가)?\s*)(\d+)", text)
        if count and n != 1:
            n = min(40, max(1, int(count[1])))
        name = f"이항분포 (n={n}, p={p:g})" if n != 1 else f"베르누이분포 (p={p:g})"
        xbounds, view = [-0.5, n + 0.5], "bars"
        points = [(i, math.comb(n, i) * p**i * (1-p)**(n-i)) for i in range(n+1)]
        if not math.isclose(math.fsum(y for _, y in points), 1):
            raise ArithmeticError("확률질량의 합이 1이 아닙니다.")
        checker = "binom"
    try:
        from scipy import stats
    except ImportError:
        engine = "Python"
    else:
        if checker == "binom":
            check = stats.binom(n, p).pmf
        elif checker == "poisson":
            check = stats.poisson(rate).pmf
        elif checker == "norm":
            check = stats.norm(mu, sigma).pdf
        else:
            check = stats.expon(scale=1/rate).pdf
        expected = check([x for x, _ in points])
        if not all(math.isclose(y, float(value), abs_tol=1e-12) for (_, y), value in zip(points, expected)):
            raise ArithmeticError("SciPy와 확률분포 계산이 일치하지 않습니다.")
        engine = "SciPy"
    stages = [{"points": points, "caption": name}]
    narration = [f"{name}의 예를 그립니다. " + ("선의 높이는 확률밀도입니다. 구간의 확률은 선 아래의 넓이입니다."
                                                   if view == "line" else "각 막대의 높이가 그 값이 나올 확률입니다.")]
    return {"view": view, "x": xbounds, "y": [0, max(y for _, y in points) * 1.16],
            "axis_label": "확률변수의 값", "stages": stages, "engine": engine}, narration


def descriptives(text):
    match = re.search(r"(?:자료|데이터|표본)\s*(?:는|가|[:：=])?\s*\[?\s*(-?\d+(?:\.\d+)?(?:\s*[,，]\s*-?\d+(?:\.\d+)?)+)", text)
    data = sorted(map(Fraction, re.split(r"\s*[,，]\s*", match[1]))) if match else list(map(Fraction, (2, 3, 4, 4, 5, 6, 18)))
    if len(data) > 200 or any(abs(value) > 10**9 for value in data):
        return None
    average, center = sum(data) / len(data), median(data)
    sample = bool(re.search(r"표본\s*분산|불편\s*추정", text))
    denominator = len(data) - int(sample)
    variance = sum((x-average)**2 for x in data) / denominator
    if not math.isclose(float(variance), math.fsum((float(x)-float(average))**2 for x in data) / denominator):
        raise ArithmeticError("분산 검산에 실패했습니다.")
    points = [(i+1, float(value)) for i, value in enumerate(data)]
    low, high = float(min(data)), float(max(data))
    spread = max(high-low, 1)
    stages = [{"points": points, "caption": f"평균 {float(average):.3g}", "reference": float(average)},
              {"points": points, "caption": f"중앙값 {float(center):.3g}", "reference": float(center)},
              {"points": points, "caption": f"표준편차 {math.sqrt(variance):.3g}"}]
    narration = [f"{'입력한' if match else '설명용'} 자료의 합을 자료 수로 나누면 평균은 {float(average):.3g}입니다.",
                 f"정렬한 자료의 가운데를 보면 중앙값은 {float(center):.3g}입니다.",
                 (f"제곱 편차의 합을 {'표본 크기에서 1을 뺀 값' if sample else '자료의 개수'}으로 나눕니다. "
                  f"{'표본분산' if sample else '모분산'}은 {float(variance):.3g}, 표준편차는 약 {math.sqrt(variance):.3g}입니다.")]
    return {"view": "bars", "x": [0.4, len(data)+0.6], "y": [min(0, low-spread/10), max(0,high+spread/10)],
            "axis_label": "작은 값부터 정렬한 자료", "stages": stages, "engine": "유리수 정확 계산"}, narration


def statistics_plan(text, *, title=""):
    topic = topic_for(text)
    if title and topic in (None, "distribution") and topic_for(title + "\n" + text) == "clt":
        topic = "clt"
    builders = {"clt": lambda: clt_experiment(), "lln": lambda: running_experiment(text),
                "monte": lambda: running_experiment(text, monte=True),
                "distribution": lambda: distribution_experiment(text), "descriptive": lambda: descriptives(text)}
    if topic is None:
        return None
    built = builders[topic]()
    if built is None:
        return None
    chart, narration = built
    titles = {"clt": "중심극한정리", "lln": "큰 수의 법칙", "monte": "몬테카를로 넓이 추정",
              "distribution": "확률분포", "descriptive": "자료의 중심과 산포"}
    spec = {"kind": "statistics", "topic": topic, "title": titles[topic], **chart}
    if topic == "clt" and re.search(r"(?:흰색|하얀)\s*(?:종\s*모양|곡선|기준선)", text):
        spec["reference_color"] = "#F5F6F8"
    return "\n".join(narration), narration, [{**spec, "stage": i} for i in range(len(narration))]
