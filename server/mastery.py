# -*- coding: utf-8 -*-
"""掌握度概率模型与艾宾浩斯间隔复习（P6b / 第三期复习队列共用）。

设计原则（参考 PonyNote 的「重要度与掌握度分离」理念，代码为课镜独立实现）：
- `stars`（0~5 星）只代表**重要度**，由用户手动设定或录入时指定，作答绝不修改星级；
- `mastery_prob`（0~1 掌握概率）由**作答历史**（练习次数、正确率、连续答对、样本量）驱动，
  答对一次绝不直接「毕业」；
- 三态 `mastery_state`：
    - `new`      待复习：还没有练习作答记录（attempts_count == 0）
    - `learning` 复习中：已有作答记录，但掌握概率低于阈值（默认 0.75）
    - `mastered` 已掌握：掌握概率 ≥ 阈值（或用户手动标记已掌握）
- 旧字段 `status` 保持兼容映射：`mastery_state == 'mastered'` → `'mastered'`，其余 → `'review'`；
- 艾宾浩斯间隔序列：1、2、4、7、15、30 天（答对进入下一间隔档，答错从 1 天重新开始）。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

EBBINGHAUS_DAYS: tuple[int, ...] = (1, 2, 4, 7, 15, 30)
MASTERY_THRESHOLD = float(os.environ.get("CLASSLENS_MASTERY_THRESHOLD", "0.75"))

STATE_LABELS = {"new": "待复习", "learning": "复习中", "mastered": "已掌握"}


def now_dt() -> datetime:
    return datetime.now(timezone.utc).astimezone()


def due_iso(days: int, now: datetime | None = None) -> str:
    base = now or now_dt()
    return (base + timedelta(days=max(0, int(days)))).isoformat(timespec="seconds")


def is_due(next_review_at: str | None, now: datetime | None = None) -> bool:
    if not next_review_at:
        return True
    try:
        dt = datetime.fromisoformat(str(next_review_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        cur = now or now_dt()
        return dt <= cur
    except Exception:  # noqa: BLE001 —— 时间串异常时按到期处理，不悄悄藏题
        return True


def compute_mastery_prob(attempts_count: int, correct_attempts: int, correct_streak: int) -> float:
    """根据作答历史计算掌握概率（确定性、可解释）：

    p = 0.55 * 正确率 * 样本量系数(min(1, n/4)) + 0.45 * 连续答对系数(1 - 0.55^streak)

    典型值（阈值 0.75）：
      · 只错未练 / 新错题：0.0（待复习或复习中）
      · 答对 1 次：0.34（复习中，不毕业）
      · 连续答对 2 次：0.589（复习中）
      · 连续答对 3 次：0.788 ≥ 0.75（进入已掌握）
    """
    n = max(0, int(attempts_count or 0))
    if n == 0:
        return 0.0
    c = min(n, max(0, int(correct_attempts or 0)))
    streak = max(0, min(n, int(correct_streak or 0)))
    acc = c / n
    volume_factor = min(1.0, n / 4.0)
    streak_factor = 1.0 - (0.55 ** streak)
    p = 0.55 * acc * volume_factor + 0.45 * streak_factor
    return round(min(0.99, max(0.0, p)), 3)


def state_of(prob: float, attempts_count: int, threshold: float = MASTERY_THRESHOLD) -> str:
    if prob >= threshold:
        return "mastered"
    if int(attempts_count or 0) <= 0:
        return "new"
    return "learning"


def stage_after(correct: bool, current_stage: int) -> tuple[int, int]:
    """返回 (下一间隔档位 index, 间隔天数)：答对进一档、答错回到 1 天档。"""
    cur = max(0, min(len(EBBINGHAUS_DAYS) - 1, int(current_stage or 0)))
    new_stage = min(len(EBBINGHAUS_DAYS) - 1, cur + 1) if correct else 0
    # stage 0 对应刚起步（1 天）；答对一次推进到下一档间隔
    interval = EBBINGHAUS_DAYS[new_stage]
    if not correct:
        interval = EBBINGHAUS_DAYS[0]
    return new_stage, interval


def flashcard_schedule(rating: int, current_stage: int) -> tuple[int, int]:
    """闪卡三档自评：1=不认识（重来）、2=模糊（原地巩固）、3=认识（推进下一档）。

    返回 (新 interval_stage, 间隔天数)。
    """
    cur = max(0, min(len(EBBINGHAUS_DAYS) - 1, int(current_stage or 0)))
    r = int(rating)
    if r <= 1:
        stage = 0
        days = EBBINGHAUS_DAYS[0]
    elif r == 2:
        stage = cur
        days = EBBINGHAUS_DAYS[stage]
    else:
        stage = min(len(EBBINGHAUS_DAYS) - 1, cur + 1)
        days = EBBINGHAUS_DAYS[stage]
    return stage, days
