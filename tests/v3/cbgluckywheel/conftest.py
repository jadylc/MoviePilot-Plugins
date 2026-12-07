"""藏宝阁幸运大转盘插件的测试引导。

在缺少完整 MoviePilot 宿主的独立环境中，用最小桩件替换宿主模块，
再以生产命名空间 ``app.plugins.cbgluckywheel`` 加载插件源码，
保证测试与生产使用同一份模块身份。
"""

import importlib
import sys
import types
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[3]
PLUGIN_DIR = ROOT / "plugins.v3" / "cbgluckywheel"

# 已注入的桩件标记，避免重复安装
_INSTALLED = False


class StubLogger:
    """记录日志调用的桩件。"""

    def __init__(self) -> None:
        """初始化日志记录列表。"""
        self.records: List[str] = []

    def _record(self, level: str, message: Any, *args: Any, **kwargs: Any) -> None:
        """记录一条日志。"""
        text = str(message)
        if args:
            text = text % args
        self.records.append(f"{level}: {text}")

    def info(self, message: Any, *args: Any, **kwargs: Any) -> None:
        """记录 info 日志。"""
        self._record("INFO", message, *args)

    def warning(self, message: Any, *args: Any, **kwargs: Any) -> None:
        """记录 warning 日志。"""
        self._record("WARNING", message, *args)

    def error(self, message: Any, *args: Any, **kwargs: Any) -> None:
        """记录 error 日志。"""
        self._record("ERROR", message, *args)

    def debug(self, message: Any, *args: Any, **kwargs: Any) -> None:
        """记录 debug 日志。"""
        self._record("DEBUG", message, *args)

    def exception(self, message: Any, *args: Any, **kwargs: Any) -> None:
        """记录异常日志。"""
        self._record("EXCEPTION", message, *args)


class StubEventManager:
    """事件管理器桩件。"""

    def __init__(self) -> None:
        """初始化注册表。"""
        self.registered: List[Any] = []

    def register(self, etype: Any, priority: Optional[int] = None):
        """返回装饰器，记录注册的事件类型。"""

        def decorator(func):
            self.registered.append((etype, func))
            return func

        return decorator

    def add_event_listener(self, event_type: Any, handler: Any, priority: Optional[int] = None) -> None:
        """记录事件监听注册。"""
        self.registered.append((event_type, handler))


class StubEvent:
    """事件对象桩件。"""

    def __init__(self, event_type: Any = None, event_data: Optional[Dict[str, Any]] = None):
        """构造事件对象。"""
        self.event_type = event_type
        self.event_data = event_data or {}


class StubSiteOper:
    """站点操作桩件。"""

    sites: Dict[str, Any] = {}

    def get_by_domain(self, domain: Optional[str]) -> Any:
        """按域名返回桩件站点。"""
        return type(self).sites.get(domain or "")


class StubScheduler:
    """宿主调度器桩件。"""

    once_jobs: List[Dict[str, Any]] = []
    removed_jobs: List[tuple] = []

    @staticmethod
    def add_plugin_once_job(
        plugin_id: str,
        job_id: str,
        func: Any,
        name: str,
        delay_seconds: float = 0,
        func_kwargs: Optional[dict] = None,
    ) -> bool:
        """记录一次性任务登记。"""
        StubScheduler.once_jobs.append(
            {
                "plugin_id": plugin_id,
                "job_id": job_id,
                "func": func,
                "name": name,
                "delay_seconds": delay_seconds,
            }
        )
        return True

    @staticmethod
    def remove_plugin_once_job(plugin_id: str, job_id: str) -> None:
        """记录一次性任务取消。"""
        StubScheduler.removed_jobs.append((plugin_id, job_id))


class StubRequestUtils:
    """HTTP 客户端桩件。"""

    # 预设的响应内容
    responses: List[Any] = []
    # 已发出的请求记录
    calls: List[Dict[str, Any]] = []
    # 构造函数入参
    init_kwargs: Optional[Dict[str, Any]] = None

    def __init__(self, **kwargs: Any) -> None:
        """记录构造入参。"""
        StubRequestUtils.init_kwargs = kwargs
        self._cookies = kwargs.get("cookies")

    def post_res(self, url: str, **kwargs: Any) -> Any:
        """返回预设的 POST 响应。"""
        StubRequestUtils.calls.append({"method": "post", "url": url, **kwargs})
        return self._next_response()

    def get_res(self, url: str, **kwargs: Any) -> Any:
        """返回预设的 GET 响应。"""
        StubRequestUtils.calls.append({"method": "get", "url": url, **kwargs})
        return self._next_response()

    @staticmethod
    def _next_response() -> Any:
        """取出下一个预设响应。"""
        if not StubRequestUtils.responses:
            return None
        return StubRequestUtils.responses.pop(0)

    def close(self) -> None:
        """关闭客户端。"""


class StubHttpResponse:
    """HTTP 响应桩件。"""

    def __init__(self, status_code: int = 200, text: str = ""):
        """构造响应。"""
        self.status_code = status_code
        self.text = text

    def close(self) -> None:
        """关闭响应。"""


class StubApiResponse(BaseModel):
    """统一接口响应结构桩件，字段与宿主 app.schemas.Response 保持一致。"""

    success: bool = True
    message: str = ""
    data: Any = None


class StubPluginBase:
    """插件基类桩件。"""

    def __init__(self) -> None:
        """初始化配置与数据存储。"""
        self._config: Dict[str, Any] = {}
        self._data: Dict[str, Any] = {}
        self.messages: List[Dict[str, Any]] = []

    def update_config(self, config: Dict[str, Any], plugin_id: Optional[str] = None) -> bool:
        """保存配置。"""
        self._config.update(config or {})
        return True

    def get_config(self, plugin_id: Optional[str] = None) -> Dict[str, Any]:
        """读取配置。"""
        return self._config

    def save_data(self, key: str, value: Any, plugin_id: Optional[str] = None) -> None:
        """保存插件数据。"""
        self._data[key] = value

    def get_data(self, key: Optional[str] = None, plugin_id: Optional[str] = None) -> Any:
        """读取插件数据。"""
        if key is None:
            return self._data
        return self._data.get(key)

    def del_data(self, key: str, plugin_id: Optional[str] = None) -> Any:
        """删除插件数据。"""
        return self._data.pop(key, None)

    def post_message(self, **kwargs: Any) -> None:
        """记录发送的通知。"""
        self.messages.append(kwargs)


def _module(name: str, **attributes: Any) -> types.ModuleType:
    """构造一个带指定属性的模块桩件。"""
    module = types.ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


def _install_stubs() -> None:
    """安装宿主模块桩件。"""
    if _INSTALLED:
        return

    app = types.ModuleType("app")
    app.__path__ = []  # 标记为包，便于子模块导入
    sys.modules["app"] = app

    sdk = types.ModuleType("app.sdk")
    sdk.__path__ = []
    sys.modules["app.sdk"] = sdk

    sys.modules["app.sdk.plugin"] = _module(
        "app.sdk.plugin", _PluginBase=StubPluginBase
    )

    sys.modules["app.sdk.logging"] = _module("app.sdk.logging", logger=StubLogger())
    sys.modules["app.sdk.events"] = _module(
        "app.sdk.events",
        Event=StubEvent,
        EventManager=StubEventManager,
        eventmanager=StubEventManager(),
    )
    sys.modules["app.sdk.scheduler"] = _module(
        "app.sdk.scheduler",
        add_plugin_once_job=StubScheduler.add_plugin_once_job,
        remove_plugin_once_job=StubScheduler.remove_plugin_once_job,
    )
    sys.modules["app.sdk.network"] = _module(
        "app.sdk.network", RequestUtils=StubRequestUtils
    )
    sys.modules["app.db.oper.site"] = _module(
        "app.db.oper.site", SiteOper=StubSiteOper
    )
    sys.modules["app.schemas"] = _module("app.schemas", Response=StubApiResponse)
    sys.modules["app.schemas.types"] = _module(
        "app.schemas.types",
        EventType=_module(
            "EventType", PluginAction="plugin.action"
        ),
        MessageType=_module(
            "MessageType",
            Plugin="插件",
            SiteMessage="站点",
        ),
    )


def load_plugin():
    """以生产命名空间加载插件主模块。

    :return: 插件主模块
    """
    _install_stubs()
    plugin_id = "cbgluckywheel"
    package_name = f"app.plugins.{plugin_id}"
    if package_name in sys.modules:
        return sys.modules[package_name]

    app_plugins = types.ModuleType("app.plugins")
    app_plugins.__path__ = []
    sys.modules["app.plugins"] = app_plugins

    spec = importlib.util.spec_from_file_location(
        package_name, PLUGIN_DIR / "__init__.py", submodule_search_locations=[str(PLUGIN_DIR)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[package_name] = module
    app_plugins.cbgluckywheel = module
    spec.loader.exec_module(module)
    return module


def load_submodule(name: str):
    """加载插件的子模块。

    :param name: 子模块名称，如 constants
    :return: 子模块对象
    """
    _install_stubs()
    package_name = "app.plugins.cbgluckywheel"
    load_plugin()
    full_name = f"{package_name}.{name}"
    if full_name in sys.modules:
        return sys.modules[full_name]
    spec = importlib.util.spec_from_file_location(
        full_name, PLUGIN_DIR / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    return module


def reset_stubs() -> None:
    """重置所有桩件状态。"""
    StubRequestUtils.responses = []
    StubRequestUtils.calls = []
    StubRequestUtils.init_kwargs = None
    StubScheduler.once_jobs = []
    StubScheduler.removed_jobs = []
    StubSiteOper.sites = {}
