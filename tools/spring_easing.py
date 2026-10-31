"""스프링 곡선을 CSS linear()로 만든다. 매개변수 뜻은 Motion 문서(bounce, visualDuration)를 따른다.
질량 1, 강성 k = (2π / (visualDuration·1.2))², 감쇠 c = 2·(1 − bounce)·√k (감쇠비 = 1 − bounce).
출력을 static/motion.css의 --ease-spring-* 토큰에 그대로 붙인다(docs/product/MOTION_SITE_PROMPT.md §5.2).
사용: python tools/spring_easing.py"""
import math
import sys

sys.stdout.reconfigure(encoding="utf-8")


def spring(bounce, visual, eps=0.002, points=None):
    k = (2 * math.pi / (visual * 1.2)) ** 2
    w = math.sqrt(k)
    z = max(0.05, min(1.0, 1 - bounce))

    def x(t):
        if z >= 1:
            return 1 - math.exp(-w * t) * (1 + w * t)
        wd = w * math.sqrt(1 - z * z)
        return 1 - math.exp(-z * w * t) * (math.cos(wd * t) + (z * w / wd) * math.sin(wd * t))

    # 끝: 이 시점 뒤로 1에서 eps 넘게 벗어나지 않는 가장 이른 시각
    dt = 0.001
    t, last_out = 0.0, 0.0
    while t < 3:
        if abs(x(t) - 1) > eps:
            last_out = t
        t += dt
    total = math.ceil((last_out + dt) * 100) / 100
    n = points or max(24, int(total * 60))
    vals = [round(x(total * i / n), 3) for i in range(n + 1)]
    vals[-1] = 1
    peak = max(vals)
    t_visual = next(total * i / n for i, v in enumerate(vals) if v >= 0.98)
    return total, vals, peak, t_visual


for name, b, v in [("soft", 0.0, 0.42), ("pop", 0.3, 0.5)]:
    total, vals, peak, tv = spring(b, v)
    body = ", ".join(f"{v:g}" for v in vals)
    print(f"/* spring-{name}: bounce {b}, visualDuration {v}s → 전체 {int(total*1000)}ms, 최고 {peak}, 98% 도달 {int(tv*1000)}ms, 점 {len(vals)} */")
    print(f"--ease-spring-{name}: linear({body});")
    print(f"--dur-spring-{name}: {int(total*1000)}ms;")
