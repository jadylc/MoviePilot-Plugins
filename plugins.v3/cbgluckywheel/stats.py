"""藏宝阁幸运大转盘的抽奖会话与统计。

会话负责累计抽奖结果、按自然小时归档，并统计魔力值收益。

魔力值净收益优先使用站点返回的余额差值（抽奖前后余额相减），
这是权威口径，自动涵盖 VIP 折算等站点自身规则；
站点未返回余额时，才退回到按奖品面额推算。
"""

from collections import Counter, OrderedDict
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from .constants import COST_MAGIC_POINT, get_prize


class SpinRecord:
    """单次抽奖请求的结果记录。"""

    def __init__(
        self,
        time: str,
        prize_ids: List[int],
        magic_gain: int = 0,
        magic_after: Optional[float] = None,
        extra_message: str = "",
    ):
        """记录一次抽奖的奖品列表与收益信息。

        :param time: 抽奖时间，格式 YYYY-MM-DD HH:MM:SS
        :param prize_ids: 本次抽中的奖品 ID 列表
        :param magic_gain: 本次获得的魔力值合计
        :param magic_after: 本次抽奖后的站点魔力值余额
        :param extra_message: 站点附加说明，例如 VIP 折算提示
        """
        self.time = time
        self.prize_ids = list(prize_ids)
        self.magic_gain = magic_gain
        self.magic_after = magic_after
        self.extra_message = extra_message

    def to_dict(self) -> Dict[str, Any]:
        """转换为可持久化的字典。"""
        return {
            "time": self.time,
            "prize_ids": list(self.prize_ids),
            "magic_gain": self.magic_gain,
            "magic_after": self.magic_after,
            "extra_message": self.extra_message,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "SpinRecord":
        """从持久化字典还原抽奖记录。"""
        prize_ids = data.get("prize_ids")
        if not isinstance(prize_ids, list):
            prize_ids = []
        try:
            magic_gain = int(data.get("magic_gain") or 0)
        except (TypeError, ValueError):
            magic_gain = 0
        magic_after = data.get("magic_after")
        if magic_after is not None:
            try:
                magic_after = float(magic_after)
            except (TypeError, ValueError):
                magic_after = None
        return SpinRecord(
            str(data.get("time") or ""),
            prize_ids,
            magic_gain,
            magic_after,
            str(data.get("extra_message") or ""),
        )


class PrizeStat:
    """单个奖品的累计统计。"""

    def __init__(self, name: str, count: int = 0, magic: int = 0):
        """记录奖品名称、出现次数与累计魔力值收益。

        :param name: 奖品名称
        :param count: 出现次数
        :param magic: 该奖品累计带来的魔力值
        """
        self.name = name
        self.count = count
        self.magic = magic

    def to_dict(self) -> Dict[str, Any]:
        """转换为可持久化的字典。"""
        return {"name": self.name, "count": self.count, "magic": self.magic}


class HourBucket:
    """单个自然小时内累计的抽奖结果。"""

    def __init__(self, hour: str):
        """按自然小时标识创建归档桶。

        :param hour: 小时标识，格式 YYYY-MM-DD HH
        """
        self.hour = hour
        self.draw_count = 0
        self.win_count = 0
        self.magic_gain = 0
        self.magic_spent = 0
        # 按站点余额差值累计的真实收益，站点未返回余额时保持 0
        self.magic_delta = 0
        # 是否已采集到站点余额差值
        self.has_delta = False
        self.prizes: "OrderedDict[str, PrizeStat]" = OrderedDict()

    def add(self, prize_ids: Iterable[int]) -> None:
        """把一次抽奖的奖品并入当前小时的统计。"""
        for prize_id in prize_ids:
            prize = get_prize(prize_id)
            self.draw_count += 1
            if prize.win:
                self.win_count += 1
            if prize.kind == "magic":
                self.magic_gain += prize.magic
            stat = self.prizes.get(prize.name)
            if stat is None:
                stat = PrizeStat(prize.name)
                self.prizes[prize.name] = stat
            stat.count += 1
            if prize.kind == "magic":
                stat.magic += prize.magic

    def add_spent(self, spent: int) -> None:
        """累加本小时实际消耗的魔力值。"""
        self.magic_spent += spent

    def add_delta(self, delta: Optional[int]) -> None:
        """累加一次抽奖带来的站点余额差值。

        :param delta: 本次抽奖前后余额差，站点未返回余额时为 None
        """
        if delta is None:
            return
        self.magic_delta += delta
        self.has_delta = True

    def to_dict(self) -> Dict[str, Any]:
        """转换为可持久化的字典。"""
        return {
            "hour": self.hour,
            "draw_count": self.draw_count,
            "win_count": self.win_count,
            "magic_gain": self.magic_gain,
            "magic_spent": self.magic_spent,
            "magic_delta": self.magic_delta,
            "has_delta": self.has_delta,
            "prizes": [stat.to_dict() for stat in self.prizes.values()],
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "HourBucket":
        """从持久化字典还原小时归档。"""
        bucket = HourBucket(str(data.get("hour") or ""))
        for key, default in (
            ("draw_count", 0),
            ("win_count", 0),
            ("magic_gain", 0),
            ("magic_spent", 0),
            ("magic_delta", 0),
        ):
            try:
                setattr(bucket, key, int(data.get(key) or default))
            except (TypeError, ValueError):
                setattr(bucket, key, default)
        bucket.has_delta = bool(data.get("has_delta"))
        prizes = data.get("prizes")
        if isinstance(prizes, list):
            for item in prizes:
                if not isinstance(item, dict):
                    continue
                try:
                    count = int(item.get("count") or 0)
                except (TypeError, ValueError):
                    count = 0
                try:
                    magic = int(item.get("magic") or 0)
                except (TypeError, ValueError):
                    magic = 0
                bucket.prizes[str(item.get("name") or "")] = PrizeStat(
                    str(item.get("name") or ""), count, magic
                )
        return bucket


class SpinSession:
    """一次抽奖会话的累计结果。

    会话跨请求持续存在，用于统计整轮任务与整点归档的中奖明细。

    魔力值收益以站点返回的余额差值为准：相邻两次抽奖的余额相减，
    得到的就是这一批抽奖的真实收益（含 VIP 折算等站点规则）。
    """

    def __init__(self) -> None:
        """初始化空的会话统计。"""
        self.draw_count = 0
        self.win_count = 0
        # 按奖品面额推算的魔力值收益
        self.magic_gain = 0
        # 实际消耗的魔力值
        self.magic_spent = 0
        # 按站点余额差值累计的真实收益
        self.magic_delta = 0
        # 是否已采集到站点余额差值
        self.has_delta = False
        # 上一次抽奖后的站点余额
        self.last_balance: Optional[float] = None
        # 抽奖前的余额基线，用于计算首批抽奖的收益
        self.baseline: Optional[float] = None
        self.prize_counter: Counter = Counter()
        self.records: List[SpinRecord] = []
        self.extra_messages: List[str] = []

    def set_baseline(self, balance: Optional[float]) -> None:
        """设置抽奖前的余额基线。

        有了基线之后，第一批抽奖也能算出真实的魔力值收益，
        不必等第二批才有余额差值。

        :param balance: 抽奖前的站点魔力值余额
        """
        if balance is None:
            return
        self.baseline = balance
        self.last_balance = balance

    def add(
        self,
        prize_ids: List[int],
        count: int,
        time_str: Optional[str] = None,
        magic_after: Optional[float] = None,
        extra_message: str = "",
    ) -> SpinRecord:
        """把一次抽奖请求并入会话统计。

        :param prize_ids: 本次抽中的奖品 ID 列表
        :param count: 本次请求的抽奖次数
        :param time_str: 抽奖时间，缺省取当前时间
        :param magic_after: 本次抽奖后的站点魔力值余额
        :param extra_message: 站点附加说明
        :return: 本次抽奖的记录
        """
        stamp = time_str or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        magic_gain = 0
        for prize_id in prize_ids:
            prize = get_prize(prize_id)
            self.draw_count += 1
            if prize.win:
                self.win_count += 1
            if prize.kind == "magic":
                magic_gain += prize.magic
            self.prize_counter[prize.name] += 1
        self.magic_gain += magic_gain
        self.magic_spent += count * COST_MAGIC_POINT

        delta: Optional[int] = None
        if magic_after is not None:
            if self.last_balance is not None:
                delta = int(round(magic_after - self.last_balance))
                self.magic_delta += delta
                self.has_delta = True
            self.last_balance = magic_after

        record = SpinRecord(stamp, list(prize_ids), magic_gain, magic_after, extra_message)
        self.records.append(record)
        if extra_message and extra_message not in self.extra_messages:
            self.extra_messages.append(extra_message)
        return record

    @property
    def net_magic(self) -> int:
        """本次会话扣除抽奖消耗后的魔力值净收益。

        站点返回过余额时按余额差值计算，否则退回按奖品面额推算。
        """
        if self.has_delta:
            return self.magic_delta
        return self.magic_gain - self.magic_spent

    @property
    def net_magic_is_exact(self) -> bool:
        """净收益是否来自站点余额差值这一权威口径。"""
        return self.has_delta

    @property
    def last_delta(self) -> Optional[int]:
        """最近一次抽奖带来的站点余额差值。

        站点未返回余额时返回 None；设置了抽奖前基线时首批也能得出差值。
        """
        if not self.records:
            return None
        current = self.records[-1].magic_after
        if current is None:
            return None
        previous = self.records[-2].magic_after if len(self.records) >= 2 else self.baseline
        if previous is None:
            return None
        return int(round(current - previous))

    def prize_summary(self) -> List[Dict[str, Any]]:
        """按中奖次数降序返回奖品分布。"""
        return [
            {"name": name, "count": count}
            for name, count in self.prize_counter.most_common()
        ]

    def win_detail(self) -> List[str]:
        """返回所有中奖奖品的多行明细文本。"""
        details = []
        for record in self.records:
            for prize_id in record.prize_ids:
                prize = get_prize(prize_id)
                if prize.win:
                    details.append(f"{record.time} {prize.name}")
        return details


def hour_key(time_str: Optional[str] = None) -> str:
    """返回指定时间所属自然小时的归档标识。"""
    if time_str:
        try:
            parsed = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            parsed = datetime.now()
    else:
        parsed = datetime.now()
    return parsed.strftime("%Y-%m-%d %H")


def summarize_bucket(bucket: Optional[HourBucket]) -> Dict[str, Any]:
    """把小时归档转换为统计展示用的字典。

    采集到站点余额差值时按差值计算净收益，否则按奖品面额推算。
    """
    if bucket is None:
        return {
            "hour": "",
            "draw_count": 0,
            "win_count": 0,
            "magic_gain": 0,
            "magic_spent": 0,
            "net_magic": 0,
            "exact": False,
            "prizes": [],
        }
    magic_spent = bucket.magic_spent or bucket.draw_count * COST_MAGIC_POINT
    if bucket.has_delta:
        net_magic = bucket.magic_delta
    else:
        net_magic = bucket.magic_gain - magic_spent
    return {
        "hour": bucket.hour,
        "draw_count": bucket.draw_count,
        "win_count": bucket.win_count,
        "magic_gain": bucket.magic_gain,
        "magic_spent": magic_spent,
        "net_magic": net_magic,
        "exact": bucket.has_delta,
        "prizes": [stat.to_dict() for stat in bucket.prizes.values()],
    }
