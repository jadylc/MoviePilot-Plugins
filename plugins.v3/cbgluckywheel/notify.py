"""藏宝阁幸运大转盘的通知文案生成。

把统计结果渲染为不同场景的通知文本，插件主类只负责调用发送。

报告会把被站点折算的奖品单独标出，例如等级达标时 VIP 被折算为 5 万魔力，
这样能看清收益里有多少来自折算而不是奖品本身。
"""

from typing import Any, Dict, List

from .constants import COST_MAGIC_POINT
from .stats import HourBucket, SpinSession, summarize_bucket


def _format_magic(value: float) -> str:
    """把魔力值格式化为带千分位的文本。"""
    return f"{value:,.1f}".rstrip("0").rstrip(".") if isinstance(value, float) else f"{value:,}"


def _net_label(exact: bool) -> str:
    """返回净收益的来源标注。

    收益口径为奖品面额加站点说明的折算金额，与站点余额一致，
    因此不再附加来源标注，保留参数以便将来区分口径。
    """
    return ""


def _prize_lines(prizes: List[Dict[str, Any]], limit: int = 12) -> str:
    """把奖品分布渲染为多行文本。

    被折算的奖品会标注折算次数与折算金额。
    """
    if not prizes:
        return "  无"
    lines = []
    for item in prizes[:limit]:
        name = item.get("name") or "未知"
        count = item.get("count") or 0
        converted_count = item.get("converted_count") or 0
        converted_magic = item.get("converted_magic") or 0
        if converted_count:
            lines.append(
                f"  {name} x {count}（其中 {converted_count} 个折算为 "
                f"{_format_magic(converted_magic)} 魔力）"
            )
        else:
            lines.append(f"  {name} x {count}")
    if len(prizes) > limit:
        lines.append(f"  等共 {len(prizes)} 种奖品")
    return "\n".join(lines)


def _converted_line(converted_count: int, converted_magic: int) -> str:
    """生成折算说明行，没有折算时返回空文本。

    折算是站点把 VIP 之类的奖品换成魔力值，金额已计入收益合计。
    """
    if not converted_count:
        return ""
    return (
        f"  其中折算获得：{converted_count} 个奖品被折算为 "
        f"{_format_magic(converted_magic)} 魔力\n"
    )


def _extra_message_lines(messages: List[str]) -> str:
    """把站点附加说明渲染为多行文本。"""
    if not messages:
        return ""
    return "\n".join(f"  说明：{text}" for text in messages)


def build_hour_report(bucket: HourBucket) -> str:
    """生成整点归档通知文本。

    :param bucket: 已归档的自然小时统计
    :return: 通知正文
    """
    summary = summarize_bucket(bucket)
    exact = summary.get("exact", False)
    text = (
        f"🕐 {summary['hour']} 整点报告\n"
        f"  抽奖次数：{summary['draw_count']}\n"
        f"  中奖次数：{summary['win_count']}\n"
        f"  收益合计：{_format_magic(summary['magic_gain'])}\n"
        f"  抽奖消耗：{_format_magic(summary['magic_spent'])}\n"
        f"  净收益：{_format_magic(summary['net_magic'])}{_net_label(exact)}\n"
        f"{_converted_line(summary.get('converted_count', 0), summary.get('converted_magic', 0))}"
        f"  奖品分布：\n{_prize_lines(summary['prizes'])}"
    )
    return text


def build_task_report(session: SpinSession) -> str:
    """生成一轮任务完成汇总通知文本。

    :param session: 本轮任务的抽奖会话
    :return: 通知正文
    """
    text = (
        f"🎯 本轮抽奖完成\n"
        f"  抽奖次数：{session.draw_count}\n"
        f"  中奖次数：{session.win_count}\n"
        f"  收益合计：{_format_magic(session.magic_gain)}\n"
        f"  抽奖消耗：{_format_magic(session.magic_spent)}\n"
        f"  净收益：{_format_magic(session.net_magic)}{_net_label(session.net_magic_is_exact)}\n"
        f"{_converted_line(session.converted_count_total, session.converted_magic_total)}"
        f"  奖品分布：\n{_prize_lines(session.prize_summary())}"
    )
    extra = _extra_message_lines(session.extra_messages)
    return f"{text}\n{extra}" if extra else text


def build_stop_report(session: SpinSession, reason: str) -> str:
    """生成任务提前停止时的通知文本。

    :param session: 已累计的抽奖会话
    :param reason: 停止原因说明
    :return: 通知正文
    """
    text = (
        f"⚠️ 抽奖任务提前停止\n"
        f"  停止原因：{reason}\n"
        f"  抽奖次数：{session.draw_count}\n"
        f"  中奖次数：{session.win_count}\n"
        f"  收益合计：{_format_magic(session.magic_gain)}\n"
        f"  抽奖消耗：{_format_magic(session.magic_spent)}\n"
        f"  净收益：{_format_magic(session.net_magic)}{_net_label(session.net_magic_is_exact)}\n"
        f"{_converted_line(session.converted_count_total, session.converted_magic_total)}"
        f"  奖品分布：\n{_prize_lines(session.prize_summary())}"
    )
    extra = _extra_message_lines(session.extra_messages)
    return f"{text}\n{extra}" if extra else text


def build_daily_report(buckets: List[HourBucket]) -> str:
    """生成按天汇总的通知文本。

    :param buckets: 当天各自然小时的归档
    :return: 通知正文
    """
    total_draw = sum(bucket.draw_count for bucket in buckets)
    total_win = sum(bucket.win_count for bucket in buckets)
    total_gain = sum(bucket.magic_gain for bucket in buckets)
    total_spent = sum(bucket.magic_spent for bucket in buckets) or (
        total_draw * COST_MAGIC_POINT
    )
    total_net = total_gain - total_spent
    converted_count = 0
    converted_magic = 0
    counter: Dict[str, int] = {}
    merged: Dict[str, Dict[str, Any]] = {}
    for bucket in buckets:
        for stat in bucket.prizes.values():
            counter[stat.name] = counter.get(stat.name, 0) + stat.count
            converted_count += stat.converted_count
            converted_magic += stat.converted_magic
            item = merged.setdefault(
                stat.name,
                {
                    "name": stat.name,
                    "count": 0,
                    "magic": 0,
                    "converted_count": 0,
                    "converted_magic": 0,
                },
            )
            item["count"] += stat.count
            item["magic"] += stat.magic
            item["converted_count"] += stat.converted_count
            item["converted_magic"] += stat.converted_magic
    prizes = sorted(merged.values(), key=lambda item: item["count"], reverse=True)
    day = buckets[0].hour[:10] if buckets else ""
    return (
        f"📅 {day} 抽奖日报\n"
        f"  抽奖次数：{total_draw}\n"
        f"  中奖次数：{total_win}\n"
        f"  收益合计：{_format_magic(total_gain)}\n"
        f"  抽奖消耗：{_format_magic(total_spent)}\n"
        f"  净收益：{_format_magic(total_net)}{_net_label(False)}\n"
        f"{_converted_line(converted_count, converted_magic)}"
        f"  奖品分布：\n{_prize_lines(prizes)}"
    )
