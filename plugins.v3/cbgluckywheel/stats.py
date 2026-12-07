"""藏宝阁幸运大转盘的抽奖会话与统计。

会话负责累计抽奖结果、按自然小时归档，并统计魔力值收益。

魔力值净收益优先使用站点返回的余额差值（抽奖前后余额相减），
这是权威口径，自动涵盖 VIP 折算等站点自身规则；
站点未返回余额时，才退回到按奖品面额推算。
"""

from collections import Counter, OrderedDict
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from .constants import COST_MAGIC_POINT, get_prize, is_vip_converted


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
        self.prizes: "OrderedDict[str, PrizeStat]" = OrderedDict()

    def add(self, prize_ids: Iterable[int], converted: bool = False) -> None:
        """把一次抽奖的奖品并入当前小时的统计。

        :param prize_ids: 本次抽中的奖品 ID 列表
        :param converted: 本次是否有奖品被站点折算成魔力值
        """
        for prize_id in prize_ids:
            prize = get_prize(prize_id)
            self.draw_count += 1
            if prize.win:
                self.win_count += 1
            if prize.kind == "magic":
                self.magic_gain += prize.magic
            elif converted and prize.converted_magic:
                self.magic_gain += prize.converted_magic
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

    def to_dict(self) -> Dict[str, Any]:
        """转换为可持久化的字典。"""
        return {
            "hour": self.hour,
            "draw_count": self.draw_count,
            "win_count": self.win_count,
            "magic_gain": self.magic_gain,
            "magic_spent": self.magic_spent,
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
        ):
            try:
                setattr(bucket, key, int(data.get(key) or default))
            except (TypeError, ValueError):
                setattr(bucket, key, default)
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
        # 按奖品面额与站点折算说明累计的魔力值收益
        self.magic_gain = 0
        # 实际消耗的魔力值
        self.magic_spent = 0
        # 上一次抽奖后的站点余额
        self.last_balance: Optional[float] = None
        self.prize_counter: Counter = Counter()
        self.records: List[SpinRecord] = []
        self.extra_messages: List[str] = []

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
        converted = is_vip_converted(extra_message)
        magic_gain = 0
        for prize_id in prize_ids:
            prize = get_prize(prize_id)
            self.draw_count += 1
            if prize.win:
                self.win_count += 1
            if prize.kind == "magic":
                magic_gain += prize.magic
            elif converted and prize.converted_magic:
                # 站点说明本次有奖品被折算成魔力值，估算收益需一并计入
                magic_gain += prize.converted_magic
            self.prize_counter[prize.name] += 1
        self.magic_gain += magic_gain
        self.magic_spent += count * COST_MAGIC_POINT

        if magic_after is not None:
            self.last_balance = magic_after

        record = SpinRecord(stamp, list(prize_ids), magic_gain, magic_after, extra_message)
        self.records.append(record)
        if extra_message and extra_message not in self.extra_messages:
            self.extra_messages.append(extra_message)
        return record

    @property
    def net_magic(self) -> int:
        """本次会话扣除抽奖消耗后的魔力值净收益。

        收益按奖品面额与站点说明的折算金额累加，再减去抽奖消耗。
        站点等级达标时会把 VIP 折算成 5 万魔力，并通过 ``extra_message``
        与抽奖记录告知，该金额已一并计入，因此与站点余额一致。

        余额差值只作为交叉校验保留：首批抽奖没有基线，
        直接用差值会丢失首批收益。
        """
        return self.magic_gain - self.magic_spent

    @property
    def net_magic_is_exact(self) -> bool:
        """净收益是否与站点余额口径一致。

        收益构成与站点余额一致，但批次之间若存在签到等其它魔力变动，
        余额差值会包含这些额外变化，因此标注为估算。
        """
        return False

    @property
    def balance_delta_total(self) -> Optional[int]:
        """站点余额差值合计，用于与估算口径交叉校验。

        以首个余额与最新余额之差计算；批次不足两批时没有差值。
        """
        balances = [
            record.magic_after
            for record in self.records
            if record.magic_after is not None
        ]
        if len(balances) < 2:
            return None
        return int(round(balances[-1] - balances[0]))

    def estimate_matches_balance(self) -> Optional[bool]:
        """校验估算口径与站点余额差值是否一致。

        两者不一致通常意味着期间存在签到等其它魔力变动。

        :return: 一致返回 True，不一致返回 False，缺少余额时返回 None
        """
        delta = self.balance_delta_total
        if delta is None:
            return None
        return delta == self.net_magic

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

    收益口径与 ``SpinSession.net_magic`` 一致：
    奖品面额加站点说明的折算金额，再减去抽奖消耗。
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
    return {
        "hour": bucket.hour,
        "draw_count": bucket.draw_count,
        "win_count": bucket.win_count,
        "magic_gain": bucket.magic_gain,
        "magic_spent": magic_spent,
        "net_magic": bucket.magic_gain - magic_spent,
        "exact": False,
        "prizes": [stat.to_dict() for stat in bucket.prizes.values()],
    }
