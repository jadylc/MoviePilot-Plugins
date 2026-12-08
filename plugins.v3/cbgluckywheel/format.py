"""藏宝阁幸运大转盘的数字格式化工具。

金额、容量与时长都按可读性优先展示：
魔力值等大数字用「万 / 亿」压缩，容量按 GB→TB→PB 进位，
累计天数转换成「年 + 天」，避免出现一长串需要数零的数字。
"""

from typing import Any

# 容量进位基数为 1024，与站点页面显示口径一致
_GB_PER_TB = 1024
_GB_PER_PB = 1024 * 1024

# 天数进位基数
_DAYS_PER_YEAR = 365


def format_amount(value: Any) -> str:
    """把大数字压缩成带「万 / 亿」的文本。

    小于一万时保留原值，超过一万按万、超过一亿按亿展示，
    最多保留两位小数并去掉无意义的末尾零。

    :param value: 待格式化的数值
    :return: 形如 ``1.37亿``、``7568``、``3.02亿`` 的文本
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    sign = "-" if number < 0 else ""
    number = abs(number)
    if number >= 1_0000_0000:
        return f"{sign}{_trim(number / 1_0000_0000)}亿"
    if number >= 1_0000:
        return f"{sign}{_trim(number / 1_0000)}万"
    return f"{sign}{_trim(number)}"


def format_signed_amount(value: Any) -> str:
    """把大数字压缩并带上正负号。

    :param value: 待格式化的数值
    :return: 形如 ``+1.37亿``、``-437万`` 的文本
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    text = format_amount(abs(number))
    return f"-{text}" if number < 0 else f"+{text}"


def format_count(value: Any) -> str:
    """格式化次数类数字，千位以内原样展示，超过后按万/亿压缩。

    次数不需要精确到个位，压缩后更易读。

    :param value: 待格式化的数值
    :return: 形如 ``15.09万``、``7568`` 的文本
    """
    return format_amount(value)


def format_size(gb_value: Any) -> str:
    """把 GB 总数进位成 TB / PB 组合。

    :param gb_value: 总容量，单位 GB
    :return: 形如 ``66.3 TB``、``1.02 PB 512 GB`` 的文本
    """
    try:
        total = int(round(float(gb_value)))
    except (TypeError, ValueError):
        return str(gb_value)
    if total <= 0:
        return "0 GB"
    if total >= _GB_PER_PB:
        pb, rest = divmod(total, _GB_PER_PB)
        tb, gb = divmod(rest, _GB_PER_TB)
        parts = [f"{_trim(pb)} PB"]
        if tb:
            parts.append(f"{_trim(tb)} TB")
        if gb:
            parts.append(f"{gb} GB")
        return " ".join(parts)
    if total >= _GB_PER_TB:
        tb, gb = divmod(total, _GB_PER_TB)
        parts = [f"{_trim(tb)} TB"]
        if gb:
            parts.append(f"{gb} GB")
        return " ".join(parts)
    return f"{total} GB"


def format_days(days_value: Any) -> str:
    """把累计天数进位成「年 + 天」。

    :param days_value: 总天数
    :return: 形如 ``172 年 220 天``、``128 天`` 的文本
    """
    try:
        total = int(round(float(days_value)))
    except (TypeError, ValueError):
        return str(days_value)
    if total <= 0:
        return "0 天"
    if total >= _DAYS_PER_YEAR:
        years, days = divmod(total, _DAYS_PER_YEAR)
        return f"{years} 年 {days} 天" if days else f"{years} 年"
    return f"{total} 天"


def format_percent(part: Any, total: Any, digits: int = 1) -> str:
    """计算并格式化占比。

    :param part: 部分值
    :param total: 总量值
    :param digits: 小数位数
    :return: 形如 ``12.3%`` 的文本；总量为 0 时返回 ``0%``
    """
    try:
        part_value = float(part)
        total_value = float(total)
    except (TypeError, ValueError):
        return "0%"
    if total_value <= 0:
        return "0%"
    return f"{part_value / total_value * 100:.{digits}f}%"


def _trim(number: float) -> str:
    """保留最多两位小数并去掉末尾多余的零。

    :param number: 待格式化的数值
    :return: 形如 ``1.37``、``7568`` 的文本
    """
    text = f"{number:.2f}"
    text = text.rstrip("0").rstrip(".")
    # 四舍五入后可能出现 -0，统一归零
    return "0" if text in ("-0", "") else text


def format_number(value: Any, digits: int = 0) -> str:
    """通用的数字格式化入口，等同于 :func:`format_amount`。

    保留该名称供通知等场景沿用，语义与金额压缩一致。

    :param value: 待格式化的数值
    :param digits: 兼容旧调用方的占位参数，当前不参与计算
    :return: 形如 ``1.37亿`` 的文本
    """
    del digits
    return format_amount(value)


def format_signed(value: Any, sign: str = "+", digits: int = 0) -> str:
    """带符号的数字格式化入口，等同于 :func:`format_signed_amount`。

    :param value: 待格式化的数值
    :param sign: 兼容旧调用方的占位参数，当前固定使用 ``+`` / ``-``
    :param digits: 兼容旧调用方的占位参数
    :return: 形如 ``+1.37亿`` 的文本
    """
    del sign, digits
    return format_signed_amount(value)
