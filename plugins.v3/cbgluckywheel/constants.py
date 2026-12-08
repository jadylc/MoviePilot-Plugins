"""藏宝阁幸运大转盘插件的常量与奖品定义。

集中维护站点地址、连抽档位与奖品映射，避免主类中散落魔法值。

奖品 ID 与名称取自站点 luckywheel.php 页面下发的 INITIAL_PRIZES；
站点抽奖记录接口返回的是奖品名称而非 ID，因此这里同时维护
名称到 ID 的反向映射，用于把站点记录还原成奖品 ID。
"""

from typing import Dict, List, NamedTuple, Tuple

# 藏宝阁站点地址
SITE_BASE_URL = "https://cangbao.ge"
SITE_DOMAIN = "cangbao.ge"
SPIN_API_URL = f"{SITE_BASE_URL}/api/api_luckywheel.php"
WHEEL_PAGE_URL = f"{SITE_BASE_URL}/luckywheel.php"
INDEX_URL = f"{SITE_BASE_URL}/index.php"

# 每局抽奖消耗的魔力值
COST_MAGIC_POINT = 2000

# 站点支持的连抽档位，与 luckywheel.php 页面的按钮保持一致
SUPPORTED_COUNTS: List[int] = [1, 10, 20, 50, 100]

# 本地抽奖明细保留条数上限。
# 仅用于「抽奖记录」明细展示；统计以按小时归档的全量汇总为准，不受此值影响。
MAX_HISTORY = 5000

# 单次请求超时时间（秒）
REQUEST_TIMEOUT = 30

# 详情页展示的历史条数
PAGE_HISTORY_SIZE = 50

# 「抽奖记录」分节最多展示的分组行数，避免长期运行后一次渲染过多行
MAX_HISTORY_GROUP = 50

# 账户信息缓存的过期时间（秒），过期后页面会重新采集
USER_INFO_TTL = 300


class Prize(NamedTuple):
    """转盘奖品定义。"""

    id: int
    name: str
    # 奖品归类：magic 魔力值、upload 上传量、item 道具、vip 会员、none 未中奖
    kind: str
    # 魔力值奖品对应收益，其它类型为 0
    magic: int = 0
    # 道具类奖品对应数量
    count: int = 0
    # 是否为有效中奖
    win: bool = True
    # 等级达标时该奖品被折算成的魔力值，未折算为 0
    converted_magic: int = 0


# 转盘奖品映射，取自站点 luckywheel.php 页面下发的 INITIAL_PRIZES
PRIZES: Dict[int, Prize] = {
    1: Prize(1, "魔力值1000", "magic", magic=1000),
    2: Prize(2, "上传量1G", "upload", count=1),
    3: Prize(3, "补签卡1张", "item", count=1),
    4: Prize(4, "彩虹ID(7天)", "item"),
    # 等级达标时 VIP 会被折算为 5 万魔力，站点通过 extra_message 告知
    5: Prize(5, "VIP(7天)", "vip", converted_magic=50000),
    6: Prize(6, "邀请码(7天)", "item"),
    7: Prize(7, "谢谢参与", "none", win=False),
    8: Prize(8, "魔力值2000", "magic", magic=2000),
    9: Prize(9, "改名卡1张", "item", count=1),
    10: Prize(10, "上传量2G", "upload", count=2),
}

# 站点返回奖品 ID 列表时的顺序，与页面转盘顺序一致
PRIZE_ORDER: List[int] = [1, 2, 3, 4, 5, 6, 9, 7, 8, 10]

# 奖品名称到奖品定义的索引，用于从小时归档里的奖品名称还原奖品归类
PRIZES_BY_NAME: Dict[str, Prize] = {prize.name: prize for prize in PRIZES.values()}

# 统计页按奖品类别展示时的分组与顺序，category 名称直接作为卡片标题
PRIZE_GROUPS: List[Tuple[str, List[str]]] = [
    ("💎 魔力值奖品", ["魔力值1000", "魔力值2000"]),
    ("👑 VIP", ["VIP(7天)"]),
    ("⬆️ 上传量奖品", ["上传量1G", "上传量2G"]),
    ("🎁 道具奖品", ["补签卡1张", "彩虹ID(7天)", "邀请码(7天)", "改名卡1张"]),
    ("🍀 谢谢参与", ["谢谢参与"]),
]

# 未在映射表中的奖品 ID 使用的占位名称
UNKNOWN_PRIZE_NAME = "未知奖品"


def get_prize(prize_id: object) -> Prize:
    """按奖品 ID 返回奖品定义，未知 ID 返回占位奖品。"""
    try:
        pid = int(prize_id)
    except (TypeError, ValueError):
        return Prize(-1, UNKNOWN_PRIZE_NAME, "unknown", win=False)
    prize = PRIZES.get(pid)
    if prize:
        return prize
    return Prize(pid, f"{UNKNOWN_PRIZE_NAME}(ID:{pid})", "unknown", win=False)


def is_vip_converted(extra_message: object) -> bool:
    """判断本次抽奖中 VIP 是否被折算成魔力值。

    站点在等级达标时会把 VIP 折算为 5 万魔力，并通过 ``extra_message`` 说明。

    :param extra_message: 抽奖接口返回的附加说明
    :return: 出现折算说明时返回 True
    """
    if not isinstance(extra_message, str) or not extra_message.strip():
        return False
    text = extra_message.replace(",", "").replace(" ", "")
    return "折算" in text


def format_prize(prize: Prize) -> str:
    """把奖品转换为通知与详情页使用的展示文本。"""
    if prize.kind == "magic":
        return f"魔力值{prize.magic}"
    if prize.kind == "upload":
        return f"上传量{prize.count}G"
    if prize.kind == "item":
        return prize.name
    return prize.name
