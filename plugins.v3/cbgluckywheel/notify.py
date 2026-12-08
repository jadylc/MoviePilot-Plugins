"""藏宝阁幸运大转盘的通知文案生成。

把统计结果渲染为不同场景的通知文本，插件主类只负责调用发送。

奖品分布会额外给出中奖概率，便于判断某个奖品实际出现频率；
数字统一按四位分组，与站点页面保持一致。
"""

from typing import Any, Dict, List

from .constants import COST_MAGIC_POINT, PRIZES_BY_NAME
from .format import (
    format_days,
    format_number,
    format_percent,
    format_signed,
    format_size,
)
from .stats import HourBucket, SpinSession, summarize_bucket


def _net_label(exact: bool) -> str:
    """返回净收益的来源标注。

    收益口径为奖品面额加站点折算金额，与站点余额一致，
    因此不再附加来源标注，保留参数以便将来区分口径。
    """
    return ""


def _prize_lines(prizes: List[Dict[str, Any]], total: int, limit: int = 12) -> str:
    """把奖品分布渲染为多行文本。

    每行附带上榜奖品占全部抽奖次数的比例，道具类按实际单位折算总量。

    :param prizes: 奖品分布列表
    :param total: 本次统计的抽奖总次数，用于计算概率
    :param limit: 最多展示的奖品数量
    """
    if not prizes:
        return "  无"
    lines = []
    for item in prizes[:limit]:
        name = item.get("name") or "未知"
        count = item.get("count") or 0
        percent = format_percent(count, total)
        lines.append(f"  {name} {_prize_amount(name, count)}（{percent}）")
    if len(prizes) > limit:
        lines.append(f"  等共 {len(prizes)} 种奖品")
    return "\n".join(lines)


def _prize_amount(name: str, count: int) -> str:
    """按奖品类型给出带单位的数量。

    时长类道具折算成总天数（如彩虹 ID 每次 7 天），
    件数类道具给出张数或个数，其余按中奖次数描述。

    :param name: 奖品名称
    :param count: 中奖次数
    :return: 形如 ``63,000 天`` 的数量文本
    """
    prize = PRIZES_BY_NAME.get(name)
    if prize is None:
        return f"{format_number(count)} 次"
    if prize.kind == "item":
        total = count * prize.count
        if prize.unit == "天":
            return format_days(total)
        return f"{format_number(total)} {prize.unit}"
    if prize.kind == "upload":
        return format_size(count * prize.count)
    return f"{format_number(count)} 次"


def _extra_message_lines(messages: List[str]) -> str:
    """把站点附加说明渲染为多行文本。"""
    if not messages:
        return ""
    return "\n".join(f"  说明：{text}" for text in messages)


def _summary_lines(
    draw_count: int,
    win_count: int,
    magic_gain: int,
    magic_spent: int,
    net_magic: int,
    exact: bool,
    prizes: List[Dict[str, Any]],
) -> str:
    """渲染通用的统计正文，供各类报告复用。"""
    return (
        f"  抽奖次数：{format_number(draw_count)}"
        f"（中奖 {format_number(win_count)}，未中奖 {format_number(draw_count - win_count)}）\n"
        f"  收益合计：{format_number(magic_gain)}\n"
        f"  抽奖消耗：{format_number(magic_spent)}\n"
        f"  净收益：{format_signed(net_magic)}{_net_label(exact)}\n"
        f"  奖品分布：\n{_prize_lines(prizes, draw_count)}"
    )


def build_hour_report(bucket: HourBucket) -> str:
    """生成整点归档通知文本。

    :param bucket: 已归档的自然小时统计
    :return: 通知正文
    """
    summary = summarize_bucket(bucket)
    return (
        f"🕐 {summary['hour']} 整点报告\n"
        + _summary_lines(
            summary["draw_count"],
            summary["win_count"],
            summary["magic_gain"],
            summary["magic_spent"],
            summary["net_magic"],
            summary.get("exact", False),
            summary["prizes"],
        )
    )


def build_task_report(session: SpinSession) -> str:
    """生成一轮任务完成汇总通知文本。

    :param session: 本轮任务的抽奖会话
    :return: 通知正文
    """
    text = (
        "🎯 本轮抽奖完成\n"
        + _summary_lines(
            session.draw_count,
            session.win_count,
            session.magic_gain,
            session.magic_spent,
            session.net_magic,
            session.net_magic_is_exact,
            session.prize_summary(),
        )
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
        + _summary_lines(
            session.draw_count,
            session.win_count,
            session.magic_gain,
            session.magic_spent,
            session.net_magic,
            session.net_magic_is_exact,
            session.prize_summary(),
        )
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
    merged: Dict[str, Dict[str, Any]] = {}
    for bucket in buckets:
        for stat in bucket.prizes.values():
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
        + _summary_lines(
            total_draw,
            total_win,
            total_gain,
            total_spent,
            total_gain - total_spent,
            False,
            prizes,
        )
    )
