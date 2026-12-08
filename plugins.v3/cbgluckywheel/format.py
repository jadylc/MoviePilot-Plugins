"""藏宝阁幸运大转盘的数字格式化工具。

站点以 4 位为一组展示魔力值等大数字（如 1234,5678,9012），
插件的详情页与通知统一沿用这一习惯，避免与站点页面看起来不一致。
"""

from typing import Any


def format_number(value: Any, digits: int = 0) -> str:
    """按四位分组格式化数字。

    :param value: 待格式化的数值，非法值原样返回字符串
    :param digits: 小数位数，0 表示取整
    :return: 形如 ``1234,5678`` 的文本
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)

    if digits > 0:
        text = f"{number:,.{digits}f}"
        integer, _, fraction = text.partition(".")
        grouped = _group_by_four(integer)
        return f"{grouped}.{fraction}" if fraction else grouped
    return _group_by_four(f"{int(round(number)):,}")


def format_signed(value: Any, sign: str = "+", digits: int = 0) -> str:
    """按四位分组格式化带符号的数字。

    :param value: 待格式化的数值
    :param sign: 正数前缀符号
    :param digits: 小数位数
    :return: 正数带指定前缀、负数带负号的文本
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    text = format_number(abs(number), digits)
    return f"-{text}" if number < 0 else f"{sign}{text}"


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


def _group_by_four(text: str) -> str:
    """把已带三位分组的整数文本重新按四位分组。

    :param text: 形如 ``1,234,567`` 或 ``1234567`` 的整数文本
    :return: 四位一组的文本
    """
    digits = text.replace(",", "")
    if not digits:
        return text
    negative = digits.startswith("-")
    if negative:
        digits = digits[1:]
    groups = []
    while len(digits) > 4:
        groups.insert(0, digits[-4:])
        digits = digits[:-4]
    groups.insert(0, digits)
    grouped = ",".join(groups)
    return f"-{grouped}" if negative else grouped
