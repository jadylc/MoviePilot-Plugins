"""藏宝阁幸运大转盘的站点接口客户端。

封装转盘抽奖接口、抽奖记录接口与首页账户信息解析，
所有请求统一走宿主稳定 SDK 的 RequestUtils。
"""

import json
import re
from typing import Any, Dict, List, NamedTuple, Optional

from app.sdk.logging import logger
from app.sdk.network import RequestUtils

from .constants import (
    INDEX_URL,
    LOG_API_URL,
    REQUEST_TIMEOUT,
    SPIN_API_URL,
    WHEEL_PAGE_URL,
)

# 浏览器 UA，站点对请求头做了基本校验
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 站点返回「未登录或会话已过期」时的错误特征
SESSION_EXPIRED_KEYWORDS = ("未登录", "会话已过期", "请先登录")

# 站点返回「魔力不足」时的错误特征
MAGIC_NOT_ENOUGH_KEYWORDS = ("魔力不足", "魔力值不足", "魔力不够")

# 首页魔力值：魔力值 </font>[<a ...>使用</a>]: 1,893,248.9
_BONUS_PATTERN = re.compile(r"魔力值\s*</font>\s*\[<a[^>]*>[^<]*</a>\]:\s*([\d,]+(?:\.\d+)?)")
# 首页上传量：上传量:</font> 7.119 TB
_UPLOAD_PATTERN = re.compile(r"上传量:</font>\s*([\d.]+\s*(?:TB|GB|MB))", re.IGNORECASE)
# 首页下载量：下载量:</font> 800.00 GB
_DOWNLOAD_PATTERN = re.compile(r"下载量:</font>\s*([\d.]+\s*(?:TB|GB|MB))", re.IGNORECASE)
# 首页分享率：分享率:</font> 9.113
_RATIO_PATTERN = re.compile(r"分享率:</font>\s*([\d.]+)")
# 首页邀请数：邀请 </font>[<a ...>发送</a>]: 1(200)
_INVITE_PATTERN = re.compile(r"邀请\s*</font>\s*\[<a[^>]*>[^<]*</a>\]:\s*(\d+)\((\d+)\)")
# 首页补签卡：补签卡: 429
_REPAIR_PATTERN = re.compile(r"补签卡[^:]*:\s*([\d,]+)")
# 首页用户名：<a href=".../userdetails.php?id=11837" ...><b>lc121a</b></a>
_USERNAME_PATTERN = re.compile(
    r"userdetails\.php\?id=\d+\"[^>]*>\s*<b>([^<]+)</b>", re.IGNORECASE
)


class SpinError(Exception):
    """抽奖接口返回的业务错误。"""

    def __init__(self, message: str, reason: str = "error"):
        """记录错误文本与归类原因。

        :param message: 面向用户的错误文本
        :param reason: 错误归类，取值 session/insufficient/unknown
        """
        super().__init__(message)
        self.message = message
        self.reason = reason


class SpinResult(NamedTuple):
    """一次抽奖请求的响应结果。

    ``new_magic_point`` 是站点返回的抽奖后魔力值余额，
    是计算真实净收益的权威依据：它已包含 VIP 折算等站点自身规则。
    """

    prize_ids: List[int]
    new_magic_point: Optional[float]
    extra_message: str


def _to_float(value: Any) -> Optional[float]:
    """把接口返回的数值文本转换为浮点数。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class CbgLuckyWheelClient:
    """藏宝阁大转盘站点接口客户端。"""

    def __init__(self, cookie: str, timeout: int = REQUEST_TIMEOUT):
        """按站点 Cookie 创建请求客户端。

        :param cookie: 站点会话 Cookie
        :param timeout: 单次请求超时时间
        """
        self._cookie = cookie or ""
        self._timeout = timeout
        self._client = RequestUtils(
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
            cookies=self._cookie,
            timeout=timeout,
            verify=False,
        )

    def close(self) -> None:
        """释放请求客户端持有的连接。"""
        try:
            self._client.close()
        except Exception as err:  # noqa: BLE001 - 关闭失败不应影响插件卸载
            logger.debug(f"藏宝阁抽奖：关闭请求客户端失败：{err}")

    def _headers(self, referer: str) -> Dict[str, str]:
        """构造带 Referer 与 Origin 的请求头。"""
        return {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Content-Type": "application/json",
            "Origin": "https://cangbao.ge",
            "Referer": referer,
        }

    def _classify_error(self, message: str) -> str:
        """按错误文本判定失败归类。"""
        text = message or ""
        if any(keyword in text for keyword in SESSION_EXPIRED_KEYWORDS):
            return "session"
        if any(keyword in text for keyword in MAGIC_NOT_ENOUGH_KEYWORDS):
            return "insufficient"
        return "unknown"

    def spin(self, count: int) -> SpinResult:
        """执行一次连抽并返回奖品 ID 列表。

        :param count: 本次抽奖次数，需为站点支持的档位
        :return: 包含奖品 ID 列表、抽奖后魔力值与站点附加说明的结果对象
        :raises SpinError: 接口返回业务错误或响应无法解析
        """
        payload = json.dumps({"count": count}, ensure_ascii=False)
        response = self._client.post_res(
            SPIN_API_URL,
            data=payload,
            headers=self._headers(WHEEL_PAGE_URL),
        )
        if response is None:
            raise SpinError("请求失败，无法连接藏宝阁", "unknown")
        try:
            status_code = response.status_code
            text = response.text
        finally:
            response.close()

        if status_code != 200:
            raise SpinError(f"接口返回 HTTP {status_code}", "unknown")

        try:
            data = response_json(text)
        except ValueError:
            raise SpinError("接口返回内容不是合法 JSON", "unknown")

        if not isinstance(data, dict):
            raise SpinError("接口返回内容格式异常", "unknown")

        status = data.get("status")
        if status == "success":
            prize_ids = data.get("prize_ids")
            if not isinstance(prize_ids, list) or not prize_ids:
                raise SpinError("接口未返回中奖信息", "unknown")
            return SpinResult(
                prize_ids=list(prize_ids),
                new_magic_point=_to_float(data.get("new_magic_point")),
                extra_message=str(data.get("extra_message") or "").strip(),
            )

        message = str(data.get("message") or data.get("msg") or "抽奖失败")
        raise SpinError(message, self._classify_error(message))

    def fetch_logs(self, page: int = 1) -> Dict[str, Any]:
        """读取站点抽奖记录。

        站点每页固定返回 20 条记录，一次抽奖对应一条记录，
        因此同一批次的记录会共享同一个时间戳。

        :param page: 页码，从 1 开始
        :return: 包含 logs、total、page 的字典
        :raises SpinError: 接口返回业务错误或响应无法解析
        """
        response = self._client.get_res(
            LOG_API_URL,
            params={"page": page},
            headers=self._headers(WHEEL_PAGE_URL),
        )
        if response is None:
            raise SpinError("请求失败，无法连接藏宝阁", "unknown")
        try:
            status_code = response.status_code
            text = response.text
        finally:
            response.close()

        if status_code != 200:
            raise SpinError(f"接口返回 HTTP {status_code}", "unknown")

        try:
            data = response_json(text)
        except ValueError:
            raise SpinError("接口返回内容不是合法 JSON", "unknown")

        if not isinstance(data, dict):
            raise SpinError("接口返回内容格式异常", "unknown")

        if data.get("status") != "success":
            message = str(data.get("message") or data.get("msg") or "读取抽奖记录失败")
            raise SpinError(message, self._classify_error(message))

        logs = data.get("logs")
        return {
            "logs": logs if isinstance(logs, list) else [],
            "total": int(data.get("total") or 0),
            "page": int(data.get("page") or page),
        }

    def fetch_user_info(self) -> Dict[str, str]:
        """解析站点首页获取账户信息。

        :return: 包含 username、bonus、upload、download、ratio、invite、repair_card 的字典
        """
        info = {
            "username": "",
            "bonus": "",
            "upload": "",
            "download": "",
            "ratio": "",
            "invite": "",
            "repair_card": "",
        }
        response = self._client.get_res(INDEX_URL, headers=self._headers(INDEX_URL))
        if response is None:
            logger.warning("藏宝阁抽奖：获取首页信息失败")
            return info
        try:
            status_code = response.status_code
            text = response.text
        finally:
            response.close()

        if status_code != 200:
            logger.warning(f"藏宝阁抽奖：首页返回 HTTP {status_code}")
            return info

        username = _USERNAME_PATTERN.search(text)
        if username:
            info["username"] = username.group(1).strip()

        bonus = _BONUS_PATTERN.search(text)
        if bonus:
            info["bonus"] = bonus.group(1).strip()

        upload = _UPLOAD_PATTERN.search(text)
        if upload:
            info["upload"] = upload.group(1).strip()

        download = _DOWNLOAD_PATTERN.search(text)
        if download:
            info["download"] = download.group(1).strip()

        ratio = _RATIO_PATTERN.search(text)
        if ratio:
            info["ratio"] = ratio.group(1).strip()

        invite = _INVITE_PATTERN.search(text)
        if invite:
            info["invite"] = f"{invite.group(1)}({invite.group(2)})"

        repair = _REPAIR_PATTERN.search(text)
        if repair:
            info["repair_card"] = repair.group(1).strip()

        return info


def response_json(text: str) -> Any:
    """解析接口返回的 JSON 文本。"""
    return json.loads(text)
