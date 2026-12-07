"""藏宝阁幸运大转盘抽奖插件。

使用站点 Cookie 定时在藏宝阁幸运大转盘执行连抽，支持 1/10/20/50/100 抽档位、
按自然小时归档的时报、按天汇总的日报，以及任务结束与异常中止时的收尾通知。
"""

import random
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from app.db.oper.site import SiteOper
from app.schemas import Response
from app.schemas.types import EventType, MessageType
from app.sdk import scheduler as scheduler_sdk
from app.sdk.events import Event, eventmanager
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from apscheduler.triggers.cron import CronTrigger

from .client import CbgLuckyWheelClient, SpinError
from .constants import (
    COST_MAGIC_POINT,
    MAX_HISTORY,
    PAGE_HISTORY_SIZE,
    SITE_DOMAIN,
    SUPPORTED_COUNTS,
    get_prize,
    is_vip_converted,
)
from .notify import (
    build_daily_report,
    build_hour_report,
    build_stop_report,
    build_task_report,
)
from .stats import HourBucket, SpinRecord, SpinSession, hour_key, summarize_bucket

# 插件默认配置
DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "onlyonce": False,
    "cron": "0 8 * * *",
    "cookie": "",
    "notify": True,
    "notify_realtime": True,
    "notify_daily": True,
    "daily_time": "23:30",
    "spin_count": 100,
    "rounds": 10,
    "loop_forever": False,
    "stop_on_insufficient": True,
    "min_interval": 2,
    "max_interval": 5,
}

# 一次性任务标识
ONCE_JOB_ID = "cbgluckywheel_once"


class SpinRecordData(BaseModel):
    """抽奖记录接口的数据结构。"""

    time: str = Field(default="", description="抽奖时间")
    prize_ids: List[int] = Field(default_factory=list, description="奖品 ID 列表")
    magic_gain: int = Field(default=0, description="本次获得的魔力值")


class HistoryData(BaseModel):
    """抽奖历史接口的数据结构。"""

    total: int = Field(default=0, description="记录总数")
    records: List[SpinRecordData] = Field(default_factory=list, description="抽奖记录")


class BucketData(BaseModel):
    """小时归档接口的数据结构。"""

    hour: str = Field(default="", description="自然小时标识")
    draw_count: int = Field(default=0, description="抽奖次数")
    win_count: int = Field(default=0, description="中奖次数")
    magic_gain: int = Field(default=0, description="获得魔力值")
    magic_spent: int = Field(default=0, description="消耗魔力值")
    net_magic: int = Field(default=0, description="魔力值净收益")
    prizes: List[dict] = Field(default_factory=list, description="奖品分布")


class SummaryData(BaseModel):
    """统计汇总接口的数据结构。"""

    buckets: List[BucketData] = Field(default_factory=list, description="按小时归档的统计")


class CbgLuckyWheel(_PluginBase):
    """藏宝阁幸运大转盘抽奖。"""

    # 插件名称
    plugin_name = "藏宝阁幸运大转盘"
    # 插件描述
    plugin_desc = "定时在藏宝阁幸运大转盘执行连抽抽奖，支持时报、日报与任务结束通知。"
    # 插件图标
    plugin_icon = "statistic.png"
    # 插件版本
    plugin_version = "1.5.0"
    # 插件作者
    plugin_author = "Jadylc"
    # 作者主页
    author_url = "https://github.com/jadylc"
    # 插件配置项ID前缀
    plugin_config_prefix = "cbgluckywheel_"
    # 加载顺序
    plugin_order = 30
    # 可使用的用户级别
    auth_level = 2

    # 配置属性
    _enabled: bool = False
    _onlyonce: bool = False
    _cron: str = ""
    _cookie: str = ""
    _notify: bool = True
    _notify_realtime: bool = True
    _notify_daily: bool = True
    _daily_time: str = "23:30"
    _spin_count: int = 100
    _rounds: int = 10
    _loop_forever: bool = False
    _stop_on_insufficient: bool = True
    _min_interval: int = 2
    _max_interval: int = 5

    # 抽奖互斥锁，避免定时任务与手动触发并发
    _spin_lock = threading.Lock()
    # 停止事件，用于中止长时间运行的循环
    _stop_event: Optional[threading.Event] = None

    def init_plugin(self, config: dict = None):
        """加载配置并按需登记立即执行任务。"""
        self.stop_service()
        if config:
            self._enabled = bool(config.get("enabled"))
            self._cron = str(config.get("cron") or "").strip()
            self._cookie = str(config.get("cookie") or "").strip()
            self._notify = bool(config.get("notify", True))
            self._notify_realtime = bool(config.get("notify_realtime", True))
            self._notify_daily = bool(config.get("notify_daily", True))
            self._daily_time = str(config.get("daily_time") or "23:30").strip()
            self._spin_count = self.__normalize_count(config.get("spin_count", 100))
            self._rounds = max(1, self.__to_int(config.get("rounds", 10), 10))
            self._loop_forever = bool(config.get("loop_forever", False))
            self._stop_on_insufficient = bool(config.get("stop_on_insufficient", True))
            self._min_interval = max(0, self.__to_int(config.get("min_interval", 2), 2))
            self._max_interval = max(
                self._min_interval, self.__to_int(config.get("max_interval", 5), 5)
            )
            self._onlyonce = bool(config.get("onlyonce", False))
            self.update_config(self.__current_config())

        if self._onlyonce:
            self._onlyonce = False
            self.update_config(self.__current_config())
            scheduler_sdk.add_plugin_once_job(
                self.__class__.__name__,
                ONCE_JOB_ID,
                self.run_spin,
                "藏宝阁幸运大转盘立即抽奖",
                delay_seconds=3,
            )

    def get_state(self) -> bool:
        """返回插件是否启用。"""
        return self._enabled

    def stop_service(self) -> None:
        """中止正在运行的抽奖循环并取消一次性任务。"""
        if self._stop_event is not None:
            self._stop_event.set()
            logger.info("藏宝阁抽奖：已请求停止正在运行的抽奖任务")
        try:
            scheduler_sdk.remove_plugin_once_job(self.__class__.__name__, ONCE_JOB_ID)
        except Exception as err:  # noqa: BLE001 - 调度器未运行时不影响停止
            logger.debug(f"藏宝阁抽奖：取消一次性任务失败：{err}")

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        """注册插件远程命令。"""
        return [
            {
                "cmd": "/cbg_lucky_wheel",
                "event": EventType.PluginAction,
                "desc": "执行藏宝阁幸运大转盘抽奖",
                "category": "站点",
                "data": {"action": "cbg_lucky_wheel_run"},
            }
        ]

    def get_api(self) -> List[Dict[str, Any]]:
        """注册插件查询接口。"""
        return [
            {
                "path": "/history",
                "endpoint": self.api_history,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询抽奖历史记录",
                "response_model": Response[HistoryData],
            },
            {
                "path": "/summary",
                "endpoint": self.api_summary,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询抽奖统计汇总",
                "response_model": Response[SummaryData],
            },
        ]

    def get_service(self) -> List[Dict[str, Any]]:
        """插件启用且配置了 cron 时注册定时任务。"""
        if not self._enabled or not self._cron:
            return []
        try:
            trigger = CronTrigger.from_crontab(self._cron)
        except Exception as err:  # noqa: BLE001 - 非法表达式不应导致插件加载失败
            logger.error(f"藏宝阁抽奖：cron 表达式无效：{err}")
            return []
        return [
            {
                "id": f"{self.__class__.__name__}.Spin",
                "name": "藏宝阁幸运大转盘抽奖",
                "trigger": trigger,
                "func": self.run_spin,
                "kwargs": {},
            }
        ]

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """返回配置页面与默认配置。"""
        cookie_value = self._cookie or self.__get_site_cookie()
        return [
            {
                "component": "VForm",
                "content": [
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "enabled",
                                            "label": "启用插件",
                                            "color": "success",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "notify",
                                            "label": "发送通知",
                                            "color": "info",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "onlyonce",
                                            "label": "立即运行一次",
                                            "color": "warning",
                                            "hint": "保存配置后立即执行一次抽奖",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VCronField",
                                        "props": {
                                            "model": "cron",
                                            "label": "执行周期",
                                            "placeholder": "0 8 * * *",
                                            "hint": "Cron 表达式，例如 0 8 * * * 表示每天 8 点执行",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VSelect",
                                        "props": {
                                            "model": "spin_count",
                                            "label": "每批抽奖次数",
                                            "items": [
                                                {"title": f"{count} 抽", "value": count}
                                                for count in SUPPORTED_COUNTS
                                            ],
                                            "hint": "单次请求的连抽档位，站点支持 1/10/20/50/100",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "rounds",
                                            "label": "每轮执行次数",
                                            "type": "number",
                                            "min": 1,
                                            "hint": "一轮任务内重复发起的抽奖批次数",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "loop_forever",
                                            "label": "持续抽到停止",
                                            "color": "success",
                                            "hint": "忽略每轮次数，直到手动停止或触发停止条件",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "stop_on_insufficient",
                                            "label": "魔力不足时中止",
                                            "color": "warning",
                                            "hint": "站点返回魔力不足时中止本轮抽奖并推送通知",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "min_interval",
                                            "label": "最小间隔（秒）",
                                            "type": "number",
                                            "min": 0,
                                            "hint": "两次请求之间的随机间隔下限",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "max_interval",
                                            "label": "最大间隔（秒）",
                                            "type": "number",
                                            "min": 0,
                                            "hint": "两次请求之间的随机间隔上限",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "notify_realtime",
                                            "label": "整点时报",
                                            "color": "info",
                                            "hint": "每个自然小时结束时推送一次该小时的抽奖小结",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "notify_daily",
                                            "label": "每日日报",
                                            "color": "info",
                                            "hint": "在指定时刻推送当天全部抽奖汇总",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "daily_time",
                                            "label": "日报推送时刻",
                                            "placeholder": "23:30",
                                            "hint": "格式 HH:MM，仅在开启每日日报时生效",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "VTextarea",
                                        "props": {
                                            "model": "cookie",
                                            "label": "🔑 藏宝阁 Cookie",
                                            "rows": 2,
                                            "placeholder": "SITE_TOTAL_ID=xxx; c_secure_pass=xxx",
                                            "hint": "留空则自动使用站点管理中 cangbao.ge 保存的 Cookie",
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "VAlert",
                                        "props": {
                                            "type": "info",
                                            "variant": "tonal",
                                            "text": (
                                                f"📌 使用说明：\n"
                                                f"1. 每局抽奖消耗 {COST_MAGIC_POINT} 魔力值\n"
                                                f"2. 每批抽奖次数可选 1/10/20/50/100 抽档位\n"
                                                f"3. 开启「持续抽到停止」后会一直抽，直到手动停止或魔力不足\n"
                                                f"4. 请求间隔在最小值与最大值之间随机取值\n"
                                                f"5. 整点时报按自然小时归档，跨小时会分别推送\n"
                                                f"6. 任务中断或魔力不足中止时会推送收尾通知"
                                            ),
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                ],
            }
        ], {
            **DEFAULT_CONFIG,
            "onlyonce": False,
            "cookie": cookie_value,
        }

    def get_page(self) -> List[dict]:
        """返回插件详情页。"""
        records = self.__get_records_raw()
        user_info = self.__get_user_info()
        today_bucket, yesterday_bucket = self.__get_recent_buckets()
        return [
            {
                "component": "VCard",
                "props": {"variant": "tonal", "class": "mb-4"},
                "content": [
                    {
                        "component": "VCardTitle",
                        "text": "👤 我的信息",
                    },
                    {
                        "component": "VCardText",
                        "content": [
                            {
                                "component": "VRow",
                                "content": [
                                    self.__info_col("用户名", user_info.get("username")),
                                    self.__info_col("💎 魔力值", user_info.get("bonus")),
                                    self.__info_col("📤 上传量", user_info.get("upload")),
                                    self.__info_col("📥 下载量", user_info.get("download")),
                                ],
                            },
                            {
                                "component": "VRow",
                                "content": [
                                    self.__info_col("📊 分享率", user_info.get("ratio")),
                                    self.__info_col("🎫 邀请数", user_info.get("invite")),
                                    self.__info_col("📋 补签卡", user_info.get("repair_card")),
                                ],
                            },
                        ],
                    },
                ],
            },
            {
                "component": "VCard",
                "props": {"variant": "tonal", "class": "mb-4"},
                "content": [
                    {
                        "component": "VCardTitle",
                        "text": "📊 抽奖统计",
                    },
                    {
                        "component": "VCardText",
                        "content": [
                            {
                                "component": "VRow",
                                "content": self.__build_statistics(records),
                            },
                            {
                                "component": "VDivider",
                                "props": {"class": "my-3"},
                            },
                            {
                                "component": "div",
                                "props": {"class": "text-subtitle-2 mb-2"},
                                "text": "收益构成",
                            },
                            {
                                "component": "VRow",
                                "content": self.__build_earning_breakdown(records),
                            },
                        ],
                    },
                ],
            },
            {
                "component": "VDivider",
                "props": {"class": "my-4"},
            },
            {
                "component": "div",
                "props": {"class": "text-h6 mb-3"},
                "text": "🏆 奖品分布",
            },
            {
                "component": "VRow",
                "content": [
                    {
                        "component": "VCol",
                        "props": {"cols": 12, "md": 6},
                        "content": [
                            {
                                "component": "VCard",
                                "props": {"variant": "tonal", "class": "h-100"},
                                "content": [
                                    {
                                        "component": "VCardTitle",
                                        "text": "今日奖品",
                                    },
                                    {
                                        "component": "VCardText",
                                        "content": [
                                            self.__summary_chart(
                                                "今日奖品分布", today_bucket
                                            ),
                                            {
                                                "component": "VRow",
                                                "props": {"dense": True},
                                                "content": self.__summary_grid(
                                                    today_bucket
                                                ),
                                            },
                                        ],
                                    },
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VCol",
                        "props": {"cols": 12, "md": 6},
                        "content": [
                            {
                                "component": "VCard",
                                "props": {"variant": "tonal", "class": "h-100"},
                                "content": [
                                    {
                                        "component": "VCardTitle",
                                        "text": "昨日奖品",
                                    },
                                    {
                                        "component": "VCardText",
                                        "content": [
                                            self.__summary_chart(
                                                "昨日奖品分布", yesterday_bucket
                                            ),
                                            {
                                                "component": "VRow",
                                                "props": {"dense": True},
                                                "content": self.__summary_grid(
                                                    yesterday_bucket
                                                ),
                                            },
                                        ],
                                    },
                                ],
                            }
                        ],
                    },
                ],
            },
            {
                "component": "VDivider",
                "props": {"class": "my-4"},
            },
            self.__build_history_section(records),
        ]

    # ------------------------------------------------------------------
    # 抽奖执行
    # ------------------------------------------------------------------

    def run_spin(self) -> None:
        """执行一轮抽奖任务。"""
        if not self._spin_lock.acquire(blocking=False):
            logger.warning("藏宝阁抽奖：已有抽奖任务正在运行，跳过本次执行")
            return
        try:
            self.__run_spin_task()
        finally:
            self._spin_lock.release()

    def __run_spin_task(self) -> None:
        """按配置执行抽奖循环，并处理归档与通知。"""
        cookie = self._cookie or self.__get_site_cookie()
        if not cookie:
            logger.error("藏宝阁抽奖：未找到 Cookie，任务终止")
            self.__notify("任务失败", "未找到藏宝阁站点 Cookie，请检查插件配置")
            return

        client = CbgLuckyWheelClient(cookie)
        session = SpinSession()
        stop_event = threading.Event()
        self._stop_event = stop_event
        stop_reason = ""
        pending_records: List[SpinRecord] = []
        try:
            logger.info(
                f"🎰 藏宝阁抽奖开始：每批 {self._spin_count} 抽，"
                f"{'持续模式' if self._loop_forever else f'共 {self._rounds} 批'}"
            )
            index = 0
            while True:
                if stop_event.is_set():
                    stop_reason = "任务被手动停止"
                    break
                index += 1
                try:
                    result = client.spin(self._spin_count)
                except SpinError as err:
                    if err.reason == "insufficient" and self._stop_on_insufficient:
                        stop_reason = f"魔力值不足（{err.message}）"
                        logger.warning(f"藏宝阁抽奖：{stop_reason}")
                        break
                    stop_reason = f"第 {index} 批抽奖失败：{err.message}"
                    logger.error(f"藏宝阁抽奖：{stop_reason}")
                    break

                record = session.add(
                    result.prize_ids,
                    self._spin_count,
                    magic_after=result.new_magic_point,
                    extra_message=result.extra_message,
                )
                self.__merge_bucket(record)

                # 持续模式下每批都写库与打日志会拖慢节奏并淹没日志：
                # 记录攒够一批再写，日志只在关键节点输出
                if self._loop_forever:
                    pending_records.append(record)
                    if len(pending_records) >= 10:
                        self.__save_records(pending_records)
                        pending_records = []
                    if index % 100 == 0:
                        logger.info(
                            f"  ✅ 已抽 {index} 批，累计 {session.draw_count} 抽，"
                            f"中奖 {session.win_count} 次"
                        )
                else:
                    self.__save_records([record])
                    logger.info(
                        f"  ✅ 第 {index} 批 {self._spin_count} 抽完成，"
                        f"累计 {session.draw_count} 抽，中奖 {session.win_count} 次"
                    )

                # 跨自然小时时立即归档上报，避免长循环把多小时的统计压在一起
                self.__flush_hour_reports()

                if not self._loop_forever and index >= self._rounds:
                    break

                delay = self.__random_interval()
                if stop_event.wait(delay):
                    stop_reason = "任务被手动停止"
                    break

            if pending_records:
                self.__save_records(pending_records)
            self.__flush_hour_reports(final=True)

            if stop_reason:
                self.__notify("任务提前停止", build_stop_report(session, stop_reason))
            else:
                self.__notify("任务完成", build_task_report(session))
        except Exception as err:  # noqa: BLE001 - 后台任务需记录异常而不是静默退出
            logger.error(f"藏宝阁抽奖：任务异常：{err}", exc_info=True)
            self.__notify("任务异常", build_stop_report(session, str(err)[:200]))
        finally:
            self._stop_event = None
            client.close()
            self.__flush_daily_report()

    def __random_interval(self) -> float:
        """返回本次请求等待的随机间隔秒数。"""
        if self._max_interval <= self._min_interval:
            return float(self._min_interval)
        return random.uniform(self._min_interval, self._max_interval)

    # ------------------------------------------------------------------
    # 归档与通知
    # ------------------------------------------------------------------

    def __merge_bucket(self, record: SpinRecord) -> None:
        """把抽奖记录并入对应自然小时的归档。

        :param record: 本次抽奖记录
        """
        buckets = self.__get_buckets()
        key = hour_key(record.time)
        bucket = buckets.get(key)
        if bucket is None:
            bucket = HourBucket(key)
            buckets[key] = bucket
        bucket.add(record.prize_ids, converted=is_vip_converted(record.extra_message))
        bucket.add_spent(len(record.prize_ids) * COST_MAGIC_POINT)
        self.__save_buckets(buckets)

    def __flush_hour_reports(self, final: bool = False) -> None:
        """推送已结束但尚未推送的自然小时归档。

        :param final: 任务结束时为 True，此时连当前小时一并上报
        """
        if not self._notify_realtime or not self._notify:
            return
        buckets = self.__get_buckets()
        reported = set(self.get_data("reported_hours") or [])
        current_hour = hour_key()
        pending = []
        for key, bucket in buckets.items():
            if key in reported:
                continue
            if not final and key >= current_hour:
                continue
            pending.append((key, bucket))
        if not pending:
            return
        for key, bucket in sorted(pending):
            self.__notify("整点时报", build_hour_report(bucket))
            reported.add(key)
        self.save_data("reported_hours", sorted(reported)[-200:])

    def __flush_daily_report(self) -> None:
        """在配置时刻推送当天日报。"""
        if not self._notify_daily or not self._notify:
            return
        target = self.__parse_daily_time()
        if target is None:
            return
        now = datetime.now()
        if now.strftime("%H:%M") < target:
            return
        today = now.strftime("%Y-%m-%d")
        if self.get_data("daily_reported_date") == today:
            return
        buckets = [
            bucket
            for key, bucket in self.__get_buckets().items()
            if key.startswith(today)
        ]
        if not buckets:
            return
        buckets.sort(key=lambda item: item.hour)
        self.__notify("每日日报", build_daily_report(buckets))
        self.save_data("daily_reported_date", today)

    def __parse_daily_time(self) -> Optional[str]:
        """解析日报推送时刻，非法配置返回 None。"""
        text = self._daily_time.strip()
        if not text:
            return None
        try:
            datetime.strptime(text, "%H:%M")
        except ValueError:
            logger.error(f"藏宝阁抽奖：日报推送时刻格式无效：{text}")
            return None
        return text

    def __notify(self, title: str, text: str) -> None:
        """按通知开关发送通知。"""
        if not self._notify:
            return
        try:
            self.post_message(
                mtype=MessageType.Plugin,
                title=f"【藏宝阁幸运大转盘】{title}",
                text=text,
            )
        except Exception as err:  # noqa: BLE001 - 通知失败不应中断抽奖
            logger.error(f"藏宝阁抽奖：发送通知失败：{err}")

    # ------------------------------------------------------------------
    # 数据存取
    # ------------------------------------------------------------------

    def __save_records(self, records: List[SpinRecord]) -> None:
        """批量保存抽奖记录，最新的排在最前。

        :param records: 待保存的抽奖记录
        """
        if not records:
            return
        history = self.__get_records_raw()
        for record in records:
            history.insert(0, record.to_dict())
        if len(history) > MAX_HISTORY:
            history = history[:MAX_HISTORY]
        self.save_data("history", history)

    def __get_records_raw(self) -> List[Dict[str, Any]]:
        """读取原始抽奖记录列表。"""
        records = self.get_data("history")
        if not isinstance(records, list):
            return []
        return [item for item in records if isinstance(item, dict)]

    def __get_buckets(self) -> Dict[str, HourBucket]:
        """读取按自然小时归档的统计数据。"""
        data = self.get_data("hour_buckets")
        if not isinstance(data, dict):
            return {}
        buckets = {}
        for key, item in data.items():
            if isinstance(item, dict):
                buckets[str(key)] = HourBucket.from_dict(item)
        return buckets

    def __save_buckets(self, buckets: Dict[str, HourBucket]) -> None:
        """保存按自然小时归档的统计数据。"""
        payload = {key: bucket.to_dict() for key, bucket in buckets.items()}
        self.save_data("hour_buckets", payload)

    def __get_recent_buckets(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """返回今日与昨日的奖品分布汇总。"""
        today = datetime.now().strftime("%Y-%m-%d")
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        today_prizes: Dict[str, Dict[str, Any]] = {}
        yesterday_prizes: Dict[str, Dict[str, Any]] = {}
        for key, bucket in self.__get_buckets().items():
            if key.startswith(today):
                target = today_prizes
            elif key.startswith(yesterday):
                target = yesterday_prizes
            else:
                continue
            for stat in bucket.prizes.values():
                item = target.setdefault(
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
        return (
            self.__counter_to_items(today_prizes),
            self.__counter_to_items(yesterday_prizes),
        )

    @staticmethod
    def __counter_to_items(counter: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """把奖品计数字典转换为按数量降序的列表。"""
        if not counter:
            return [{"name": "无记录", "count": 0}]
        return sorted(
            counter.values(),
            key=lambda item: item.get("count") or 0,
            reverse=True,
        )

    def __get_user_info(self) -> Dict[str, str]:
        """读取并缓存站点账户信息。"""
        cached = self.get_data("user_info")
        if isinstance(cached, dict) and cached:
            return cached
        cookie = self._cookie or self.__get_site_cookie()
        if not cookie:
            return {
                "username": "",
                "bonus": "",
                "upload": "",
                "download": "",
                "ratio": "",
                "invite": "",
                "repair_card": "",
            }
        client = CbgLuckyWheelClient(cookie)
        try:
            info = client.fetch_user_info()
        finally:
            client.close()
        self.save_data("user_info", info)
        return info

    # ------------------------------------------------------------------
    # 页面组件
    # ------------------------------------------------------------------

    @staticmethod
    def __info_col(label: str, value: Any) -> Dict[str, Any]:
        """构造详情页的信息列。"""
        return {
            "component": "VCol",
            "props": {"cols": 6, "md": 3},
            "content": [
                {
                    "component": "div",
                    "props": {"class": "text-caption text-medium-emphasis"},
                    "text": label,
                },
                {
                    "component": "div",
                    "props": {"class": "text-h6"},
                    "text": str(value or "-"),
                },
            ],
        }

    @staticmethod
    def __build_statistics(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """构造详情页顶部的统计卡片。

        只统计插件自身产生的记录，收益口径与通知一致：
        奖品面额加站点说明的折算金额，再减去抽奖消耗。
        """
        total = 0
        win = 0
        magic_gain = 0
        spent = 0
        converted_count = 0
        converted_magic = 0
        prize_kinds: Dict[str, int] = {}
        for record in records:
            prize_ids = record.get("prize_ids") or []
            total += len(prize_ids)
            spent += len(prize_ids) * COST_MAGIC_POINT
            converted = is_vip_converted(record.get("extra_message"))
            for prize_id in prize_ids:
                prize = get_prize(prize_id)
                if prize.win:
                    win += 1
                if prize.kind == "magic":
                    magic_gain += prize.magic
                elif converted and prize.converted_magic:
                    magic_gain += prize.converted_magic
                    converted_count += 1
                    converted_magic += prize.converted_magic
                prize_kinds[prize.kind] = prize_kinds.get(prize.kind, 0) + 1
        return [
            CbgLuckyWheel.__info_col("🎯 抽奖次数", f"{total:,}"),
            CbgLuckyWheel.__info_col("🏆 中奖次数", f"{win:,}"),
            CbgLuckyWheel.__info_col("💰 收益合计", f"{magic_gain:,}"),
            CbgLuckyWheel.__info_col("🎫 抽奖消耗", f"{spent:,}"),
            CbgLuckyWheel.__info_col("📈 净收益", f"{magic_gain - spent:,}"),
            CbgLuckyWheel.__info_col("💱 折算为魔力", f"{converted_count} 个 / {converted_magic:,}"),
            CbgLuckyWheel.__info_col("🎁 魔力值奖品", prize_kinds.get("magic", 0)),
            CbgLuckyWheel.__info_col("📦 道具奖品", prize_kinds.get("item", 0)),
            CbgLuckyWheel.__info_col("⬆️ 上传量奖品", prize_kinds.get("upload", 0)),
            CbgLuckyWheel.__info_col("👑 VIP 奖品", prize_kinds.get("vip", 0)),
            CbgLuckyWheel.__info_col("🍀 谢谢参与", prize_kinds.get("none", 0)),
        ]

    @staticmethod
    def __summary_grid(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """构造奖品分布的标签网格。"""
        if not items or (len(items) == 1 and items[0].get("name") == "无记录"):
            return [
                {
                    "component": "VCol",
                    "props": {"cols": 12},
                    "content": [
                        {
                            "component": "div",
                            "props": {"class": "text-caption text-medium-emphasis"},
                            "text": "暂无数据",
                        }
                    ],
                }
            ]
        return [
            {
                "component": "VCol",
                "props": {"cols": 12, "sm": 6, "md": 4},
                "content": [
                    {
                        "component": "VChip",
                        "props": {
                            "variant": "tonal",
                            "color": "primary",
                            "class": "ma-1",
                        },
                        "text": f"{item.get('name')} x {item.get('count')}",
                    },
                    *(
                        [
                            {
                                "component": "div",
                                "props": {
                                    "class": "text-caption text-medium-emphasis ma-1",
                                },
                                "text": (
                                    f"其中 {item.get('converted_count')} 个折算为 "
                                    f"{item.get('converted_magic', 0):,} 魔力"
                                ),
                            }
                        ]
                        if item.get("converted_count")
                        else []
                    ),
                ],
            }
            for item in items[:12]
        ]

    @staticmethod
    def __summary_chart(title: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        """构造奖品分布饼图。"""
        chart_items = [
            item
            for item in items
            if isinstance(item.get("count"), (int, float)) and item.get("count") > 0
        ]
        if not chart_items:
            return {
                "component": "div",
                "props": {"class": "text-center pa-4 text-medium-emphasis"},
                "text": "暂无数据",
            }
        return {
            "component": "VApexChart",
            "props": {
                "height": 260,
                "options": {
                    "chart": {"type": "pie"},
                    "labels": [item.get("name") for item in chart_items],
                    "title": {"text": title},
                    "legend": {"show": True, "position": "bottom"},
                    "plotOptions": {"pie": {"expandOnClick": False}},
                    "noData": {"text": "暂无数据"},
                },
                "series": [item.get("count") for item in chart_items],
            },
        }

    @staticmethod
    def __build_earning_breakdown(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """构造收益构成明细。

        把净收益拆成「奖品面额收益」「折算收益」与「抽奖消耗」三部分，
        说明收益到底来自哪里。
        """
        face_magic = 0
        converted_magic = 0
        spent = 0
        for record in records:
            prize_ids = record.get("prize_ids") or []
            spent += len(prize_ids) * COST_MAGIC_POINT
            converted = is_vip_converted(record.get("extra_message"))
            for prize_id in prize_ids:
                prize = get_prize(prize_id)
                if prize.kind == "magic":
                    face_magic += prize.magic
                elif converted and prize.converted_magic:
                    converted_magic += prize.converted_magic
        return [
            CbgLuckyWheel.__info_col("💎 奖品面额", f"+{face_magic:,}"),
            CbgLuckyWheel.__info_col("💱 折算获得", f"+{converted_magic:,}"),
            CbgLuckyWheel.__info_col("🎫 抽奖消耗", f"-{spent:,}"),
            CbgLuckyWheel.__info_col("📈 净收益", f"{face_magic + converted_magic - spent:,}"),
        ]

    @staticmethod
    def __build_history_section(records: List[Dict[str, Any]]) -> Dict[str, Any]:
        """构造可折叠的抽奖记录分节。

        记录按「抽奖次数」聚合：同样的批次规模合并成一行，
        展示批次数量、累计次数与奖品明细，避免逐批平铺。
        """
        groups = CbgLuckyWheel.__group_history(records)
        rows = CbgLuckyWheel.__build_group_rows(groups)
        table = {
            "component": "VTable",
            "props": {"density": "compact"},
            "content": [
                {
                    "component": "thead",
                    "content": [
                        {
                            "component": "tr",
                            "content": [
                                {"component": "th", "text": "每批抽数"},
                                {"component": "th", "text": "批数"},
                                {"component": "th", "text": "累计抽数"},
                                {"component": "th", "text": "奖品明细"},
                            ],
                        }
                    ],
                },
                {"component": "tbody", "content": rows},
            ],
        }
        total_batches = sum(group["batches"] for group in groups.values())
        return {
            "component": "VExpansionPanels",
            "props": {"variant": "accordion", "multiple": True},
            "content": [
                {
                    "component": "VExpansionPanel",
                    "content": [
                        {
                            "component": "VExpansionPanelTitle",
                            "content": [
                                {
                                    "component": "div",
                                    "props": {"class": "d-flex align-center"},
                                    "content": [
                                        {"component": "span", "text": "🧾 抽奖记录"},
                                        {"component": "VSpacer"},
                                        {
                                            "component": "VChip",
                                            "props": {
                                                "size": "x-small",
                                                "variant": "tonal",
                                                "color": "primary",
                                            },
                                            "text": f"{total_batches} 批 / {len(records)} 条",
                                        },
                                    ],
                                }
                            ],
                        },
                        {
                            "component": "VExpansionPanelText",
                            "content": table if groups else [
                                {
                                    "component": "div",
                                    "props": {"class": "text-medium-emphasis"},
                                    "text": "暂无记录",
                                }
                            ],
                        },
                    ],
                }
            ],
        }

    @staticmethod
    def __group_history(records: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
        """按每批抽奖次数把记录分组。

        :param records: 抽奖记录列表
        :return: 以每批抽数为键的分组信息
        """
        groups: Dict[int, Dict[str, Any]] = {}
        for record in records:
            prize_ids = record.get("prize_ids") or []
            size = len(prize_ids)
            group = groups.get(size)
            if group is None:
                group = {
                    "size": size,
                    "batches": 0,
                    "draws": 0,
                    "wins": 0,
                    "converted_count": 0,
                    "prizes": {},
                }
                groups[size] = group
            group["batches"] += 1
            group["draws"] += size
            converted = is_vip_converted(record.get("extra_message"))
            for prize_id in prize_ids:
                prize = get_prize(prize_id)
                if prize.win:
                    group["wins"] += 1
                if converted and prize.converted_magic:
                    group["converted_count"] += 1
                group["prizes"][prize.name] = group["prizes"].get(prize.name, 0) + 1
        return groups

    @staticmethod
    def __build_group_rows(groups: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """构造分组后的抽奖记录表格行。"""
        rows = []
        for size in sorted(groups, reverse=True):
            group = groups[size]
            prizes = group["prizes"]
            detail = "、".join(
                f"{name} x {count}"
                for name, count in sorted(prizes.items(), key=lambda item: item[1], reverse=True)
            )
            converted = group["converted_count"]
            if converted:
                detail += f"（其中 {converted} 个折算为魔力）"
            rows.append({
                "component": "tr",
                "content": [
                    {"component": "td", "text": f"{size} 抽"},
                    {"component": "td", "text": group["batches"]},
                    {"component": "td", "text": group["draws"]},
                    {"component": "td", "text": detail or "无"},
                ],
            })
        return rows

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------

    def __get_site_cookie(self) -> str:
        """读取站点管理中保存的藏宝阁 Cookie。"""
        try:
            site = SiteOper().get_by_domain(SITE_DOMAIN)
        except Exception as err:  # noqa: BLE001 - 站点读取失败不应阻断插件
            logger.error(f"藏宝阁抽奖：读取站点 Cookie 失败：{err}")
            return ""
        if site and site.cookie:
            return site.cookie.strip()
        return ""

    @staticmethod
    def __to_int(value: Any, default: int) -> int:
        """把配置值转换为整数，非法值返回默认值。"""
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @classmethod
    def __normalize_count(cls, value: Any) -> int:
        """把配置的抽奖次数归一化到站点支持的档位。"""
        count = cls.__to_int(value, 100)
        if count in SUPPORTED_COUNTS:
            return count
        for supported in SUPPORTED_COUNTS:
            if count <= supported:
                return supported
        return SUPPORTED_COUNTS[-1]

    def __current_config(self) -> Dict[str, Any]:
        """返回当前配置，用于写回宿主。"""
        return {
            "enabled": self._enabled,
            "onlyonce": False,
            "cron": self._cron,
            "cookie": self._cookie,
            "notify": self._notify,
            "notify_realtime": self._notify_realtime,
            "notify_daily": self._notify_daily,
            "daily_time": self._daily_time,
            "spin_count": self._spin_count,
            "rounds": self._rounds,
            "loop_forever": self._loop_forever,
            "stop_on_insufficient": self._stop_on_insufficient,
            "min_interval": self._min_interval,
            "max_interval": self._max_interval,
        }

    # ------------------------------------------------------------------
    # 接口与事件
    # ------------------------------------------------------------------

    def api_history(self) -> Response[HistoryData]:
        """返回抽奖历史记录。"""
        records = self.__get_records_raw()
        return Response(
            success=True,
            message="",
            data=HistoryData(
                total=len(records),
                records=[
                    SpinRecordData(
                        time=str(record.get("time") or ""),
                        prize_ids=list(record.get("prize_ids") or []),
                        magic_gain=int(record.get("magic_gain") or 0),
                    )
                    for record in records[:PAGE_HISTORY_SIZE]
                ],
            ),
        )

    def api_summary(self) -> Response[SummaryData]:
        """返回抽奖统计汇总。"""
        buckets = self.__get_buckets()
        return Response(
            success=True,
            message="",
            data=SummaryData(
                buckets=[BucketData(**summarize_bucket(bucket)) for _, bucket in sorted(buckets.items())]
            ),
        )

    @eventmanager.register(EventType.PluginAction)
    def handle_plugin_action(self, event: Event) -> None:
        """处理插件远程命令。"""
        event_data = event.event_data or {}
        if event_data.get("action") != "cbg_lucky_wheel_run":
            return
        if not self._enabled:
            self.post_message(
                mtype=MessageType.Plugin,
                title="【藏宝阁幸运大转盘】",
                text="插件未启用，无法执行抽奖",
            )
            return
        self.run_spin()
