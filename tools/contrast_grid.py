# 课镜重设计 token 对比压测（WCAG 相对亮度）：正文≥4.5:1、UI/大字≥3:1。
# 跑法：python tools/contrast_grid.py > docs/reports/contrast-grid.md
LIGHT = {
    "bg-base-default": "#F7F8FB", "bg-base-subtle": "#FFFFFF", "bg-base-strong": "#EEF1F6",
    "bg-instructive-subtle": "#E8EEFF", "bg-instructive-default": "#2456E6", "bg-navy": "#0E2A5C",
    "bg-success-subtle": "#E9F7EF", "bg-warning-subtle": "#FEF3E2", "bg-critical-subtle": "#FDECEC",
    "bg-lowconf-subtle": "#FFF6DE",
    "fg-base-default": "#101418", "fg-base-subtle": "#5B6472",
    "fg-instructive-default": "#2456E6", "fg-instructive-strong": "#1B43B8",
    "fg-success-strong": "#15803D", "fg-warning-strong": "#B45309", "fg-critical-strong": "#B91C1C",
    "fg-lowconf-strong": "#92600A", "fg-knockout": "#FFFFFF",
    "border-neutral-default": "#8A94A6", "border-instructive-strong": "#1B43B8",
}
DARK = {
    "bg-base-default": "#0F1420", "bg-base-subtle": "#171E2C", "bg-base-strong": "#1E2635",
    "bg-instructive-subtle": "#1D2A4A", "bg-instructive-default": "#3B63F0", "bg-navy": "#12203A",
    "bg-success-subtle": "#12291C", "bg-warning-subtle": "#2E2210", "bg-critical-subtle": "#2E1516",
    "bg-lowconf-subtle": "#2E2510",
    "fg-base-default": "#E8ECF4", "fg-base-subtle": "#9AA5B8",
    "fg-instructive-default": "#6D8DFF", "fg-instructive-strong": "#A9BCFF",
    "fg-success-strong": "#4ADE80", "fg-warning-strong": "#FBBF24", "fg-critical-strong": "#F87171",
    "fg-lowconf-strong": "#FCD34D", "fg-knockout": "#FFFFFF",
    "border-neutral-default": "#64708A", "border-instructive-strong": "#8FA8FF",
}
# (fg, bg, 要求)  正文 4.5 / UI 3.0
PAIRS = [
    ("fg-base-default", "bg-base-default", 4.5), ("fg-base-default", "bg-base-subtle", 4.5),
    ("fg-base-default", "bg-base-strong", 4.5), ("fg-base-subtle", "bg-base-default", 4.5),
    ("fg-base-subtle", "bg-base-subtle", 4.5), ("fg-base-subtle", "bg-base-strong", 4.5),
    ("fg-instructive-default", "bg-base-subtle", 4.5), ("fg-instructive-default", "bg-instructive-subtle", 4.5),
    ("fg-instructive-strong", "bg-instructive-subtle", 4.5),
    ("fg-knockout", "bg-instructive-default", 4.5), ("fg-knockout", "bg-navy", 4.5),
    ("fg-success-strong", "bg-success-subtle", 4.5), ("fg-warning-strong", "bg-warning-subtle", 4.5),
    ("fg-critical-strong", "bg-critical-subtle", 4.5), ("fg-lowconf-strong", "bg-lowconf-subtle", 4.5),
    ("fg-success-strong", "bg-base-subtle", 4.5), ("fg-warning-strong", "bg-base-subtle", 4.5),
    ("fg-critical-strong", "bg-base-subtle", 4.5), ("fg-lowconf-strong", "bg-base-subtle", 4.5),
    ("border-neutral-default", "bg-base-subtle", 3.0), ("border-instructive-strong", "bg-base-subtle", 3.0),
    ("bg-instructive-default", "bg-base-subtle", 3.0),
]


def lum(h):
    h = h.lstrip("#")
    cs = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        cs.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * cs[0] + 0.7152 * cs[1] + 0.0722 * cs[2]


def ratio(a, b):
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


print("# 课镜重设计 · 亮暗 token 对比压测表（WCAG 2.1）\n")
print("> 生成：tools/contrast_grid.py（2026-12-21）。正文≥4.5:1、UI/大字≥3:1。FAIL 行必须在 MR#13 修色后重跑。\n")
fails = 0
for name, pal in (("亮色", LIGHT), ("暗色", DARK)):
    print(f"\n## {name}\n\n| 前景 | 背景 | 比值 | 要求 | 判定 |\n|---|---|---|---|---|")
    for fg, bg, req in PAIRS:
        r = ratio(pal[fg], pal[bg])
        verdict = "PASS" if r >= req else "**FAIL**"
        if r < req:
            fails += 1
        print(f"| {fg} | {bg} | {r:.2f} | {req} | {verdict} |")
print(f"\n合计 FAIL = {fails}")
raise SystemExit(1 if fails else 0)