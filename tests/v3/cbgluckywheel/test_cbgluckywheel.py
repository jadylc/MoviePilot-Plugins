"""藏宝阁幸运大转盘插件的单元测试。

覆盖奖品映射、统计归档、通知文案、接口错误处理与抽奖主流程。
"""

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from conftest import (  # noqa: E402
    StubHttpResponse,
    StubRequestUtils,
    StubSiteOper,
    reset_stubs,
)


# ----------------------------------------------------------------------
# 常量与奖品映射
# ----------------------------------------------------------------------


def test_prize_mapping_covers_site_prizes():
    """站点全部奖品 ID 都能映射到定义。"""
    constants = load_constants()

    for prize_id in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10):
        prize = constants.get_prize(prize_id)
        assert prize.id == prize_id
        assert prize.name
        assert prize.name != constants.UNKNOWN_PRIZE_NAME


def test_thanks_prize_is_not_a_win():
    """「谢谢参与」不算中奖。"""
    constants = load_constants()

    prize = constants.get_prize(7)
    assert prize.kind == "none"
    assert prize.win is False


def test_unknown_prize_id_is_handled():
    """未知奖品 ID 返回占位定义而不是抛异常。"""
    constants = load_constants()

    prize = constants.get_prize(999)
    assert "999" in prize.name
    assert prize.win is False

    invalid = constants.get_prize("abc")
    assert invalid.win is False


def test_supported_counts_match_site_buttons():
    """支持档位与站点页面按钮一致。"""
    constants = load_constants()

    assert constants.SUPPORTED_COUNTS == [1, 10, 20, 50, 100]
    assert constants.COST_MAGIC_POINT == 2000


# ----------------------------------------------------------------------
# 统计与归档
# ----------------------------------------------------------------------


def test_session_tracks_draws_wins_and_net_magic():
    """会话累计抽奖次数、中奖次数与魔力净收益。"""
    stats = load_stats()

    session = stats.SpinSession()
    session.add([1, 7, 8], 3)
    session.add([7, 7], 2)

    assert session.draw_count == 5
    assert session.win_count == 2
    assert session.magic_gain == 3000
    assert session.magic_spent == 5 * 2000
    assert session.net_magic == 3000 - 5 * 2000


def test_session_prize_summary_sorted_by_count():
    """奖品分布按中奖次数降序返回。"""
    stats = load_stats()

    session = stats.SpinSession()
    session.add([7, 7, 1], 3)

    summary = session.prize_summary()
    assert summary[0]["name"] == "谢谢参与"
    assert summary[0]["count"] == 2
    assert summary[1]["count"] == 1


def test_hour_bucket_accumulates_prizes():
    """小时归档累计抽奖次数与奖品分布。"""
    stats = load_stats()

    bucket = stats.HourBucket("2026-12-07 10")
    bucket.add([1, 7])
    bucket.add([8])

    assert bucket.draw_count == 3
    assert bucket.win_count == 2
    assert bucket.magic_gain == 3000
    assert bucket.prizes["魔力值1000"].count == 1
    assert bucket.prizes["魔力值2000"].count == 1


def test_hour_bucket_roundtrips_through_dict():
    """小时归档可无损转换为字典并还原。"""
    stats = load_stats()

    bucket = stats.HourBucket("2026-12-07 10")
    bucket.add([1, 7, 8])

    restored = stats.HourBucket.from_dict(bucket.to_dict())
    assert restored.hour == bucket.hour
    assert restored.draw_count == bucket.draw_count
    assert restored.win_count == bucket.win_count
    assert restored.magic_gain == bucket.magic_gain
    assert restored.prizes["魔力值1000"].count == 1


def test_hour_key_groups_by_natural_hour():
    """小时标识按自然小时归类。"""
    stats = load_stats()

    assert stats.hour_key("2026-12-07 10:05:00") == "2026-12-07 10"
    assert stats.hour_key("2026-12-07 10:59:59") == "2026-12-07 10"
    assert stats.hour_key("2026-12-07 11:00:00") == "2026-12-07 11"


def test_summarize_bucket_computes_net_magic():
    """归档汇总计算消耗与净收益。"""
    stats = load_stats()

    bucket = stats.HourBucket("2026-12-07 10")
    bucket.add([1, 8])

    summary = stats.summarize_bucket(bucket)
    assert summary["draw_count"] == 2
    assert summary["magic_gain"] == 3000
    assert summary["magic_spent"] == 4000
    assert summary["net_magic"] == -1000


def test_summarize_bucket_handles_missing():
    """归档缺失时返回零值汇总。"""
    stats = load_stats()

    summary = stats.summarize_bucket(None)
    assert summary["draw_count"] == 0
    assert summary["net_magic"] == 0


# ----------------------------------------------------------------------
# 通知文案
# ----------------------------------------------------------------------


def test_hour_report_contains_key_metrics():
    """整点报告包含次数、中奖、收益与奖品分布。"""
    notify = load_notify()
    stats = load_stats()

    bucket = stats.HourBucket("2026-12-07 10")
    bucket.add([1, 7])

    text = notify.build_hour_report(bucket)
    assert "2026-12-07 10" in text
    assert "抽奖次数：2" in text
    assert "中奖次数：1" in text
    assert "净收益：-3,000" in text
    assert "魔力值1000" in text


def test_stop_report_includes_reason_and_stats():
    """停止报告包含停止原因与累计统计。"""
    notify = load_notify()
    stats = load_stats()

    session = stats.SpinSession()
    session.add([1], 1)

    text = notify.build_stop_report(session, "魔力值不足")
    assert "魔力值不足" in text
    assert "抽奖次数：1" in text


def test_daily_report_aggregates_all_buckets():
    """日报汇总当天全部小时的统计。"""
    notify = load_notify()
    stats = load_stats()

    first = stats.HourBucket("2026-12-07 10")
    first.add([1, 7])
    second = stats.HourBucket("2026-12-07 11")
    second.add([8])

    text = notify.build_daily_report([first, second])
    assert "2026-12-07" in text
    assert "抽奖次数：3" in text
    assert "中奖次数：2" in text
    assert "收益合计：3,000" in text


# ----------------------------------------------------------------------
# 站点接口
# ----------------------------------------------------------------------


def test_spin_returns_prize_ids():
    """抽奖接口返回奖品 ID 列表、余额与站点说明。"""
    client_module = load_client()
    reset_stubs()
    StubRequestUtils.responses = [
        StubHttpResponse(
            200,
            '{"status":"success","prize_ids":[1,7,8],"new_magic_point":12592524.4,'
            '"extra_message":"等级已达标，VIP奖励已自动折算为5万魔力"}',
        )
    ]

    client = client_module.CbgLuckyWheelClient("c_secure_pass=abc")
    result = client.spin(3)

    assert result.prize_ids == [1, 7, 8]
    assert result.new_magic_point == 12592524.4
    assert "VIP" in result.extra_message
    assert StubRequestUtils.calls[0]["url"].endswith("api_luckywheel.php")
    assert '"count": 3' in StubRequestUtils.calls[0]["data"]


def test_spin_without_new_magic_point():
    """站点未返回余额时余额为 None，收益退回按奖品推算。"""
    client_module = load_client()
    reset_stubs()
    StubRequestUtils.responses = [
        StubHttpResponse(200, '{"status":"success","prize_ids":[1,7]}')
    ]

    client = client_module.CbgLuckyWheelClient("c_secure_pass=abc")
    result = client.spin(2)

    assert result.prize_ids == [1, 7]
    assert result.new_magic_point is None
    assert result.extra_message == ""


def test_spin_raises_on_session_expired():
    """会话过期时抛出 session 归类的错误。"""
    client_module = load_client()
    reset_stubs()
    StubRequestUtils.responses = [
        StubHttpResponse(200, '{"status":"error","message":"未登录或会话已过期。"}')
    ]

    client = client_module.CbgLuckyWheelClient("c_secure_pass=abc")
    with pytest.raises(client_module.SpinError) as excinfo:
        client.spin(1)

    assert excinfo.value.reason == "session"


def test_spin_raises_on_insufficient_magic():
    """魔力不足时抛出 insufficient 归类的错误。"""
    client_module = load_client()
    reset_stubs()
    StubRequestUtils.responses = [
        StubHttpResponse(200, '{"status":"error","message":"魔力值不足"}')
    ]

    client = client_module.CbgLuckyWheelClient("c_secure_pass=abc")
    with pytest.raises(client_module.SpinError) as excinfo:
        client.spin(100)

    assert excinfo.value.reason == "insufficient"


def test_spin_raises_on_empty_prize_list():
    """接口未返回奖品信息时抛出错误。"""
    client_module = load_client()
    reset_stubs()
    StubRequestUtils.responses = [
        StubHttpResponse(200, '{"status":"success","prize_ids":[]}')
    ]

    client = client_module.CbgLuckyWheelClient("c_secure_pass=abc")
    with pytest.raises(client_module.SpinError):
        client.spin(1)


def test_fetch_user_info_parses_index_page():
    """首页解析能取出用户名与魔力值等账户信息。"""
    client_module = load_client()
    reset_stubs()
    html = (
        '<a href="https://cangbao.ge/userdetails.php?id=11837" class="x"><b>lc121a</b></a>'
        "<font class='color_bonus'>魔力值 </font>[<a href=\"mybonus.php\">使用</a>]: 6,870,078.9"
        "<font class='color_uploaded'>上传量:</font> 25.172 TB"
        "<font class='color_downloaded'>下载量:</font> 1.074 TB"
        "<font class='color_ratio'>分享率:</font> 22.994"
        "<font class='color_invite'>邀请 </font>[<a href=\"invite.php?id=1\">发送</a>]: 2(446)"
        "[签到已得200, 补签卡: 429]"
    )
    StubRequestUtils.responses = [StubHttpResponse(200, html)]

    client = client_module.CbgLuckyWheelClient("c_secure_pass=abc")
    info = client.fetch_user_info()

    assert info["username"] == "lc121a"
    assert info["bonus"] == "6,870,078.9"
    assert info["upload"] == "25.172 TB"
    assert info["ratio"] == "22.994"
    assert info["invite"] == "2(446)"
    assert info["repair_card"] == "429"


# ----------------------------------------------------------------------
# 插件主流程
# ----------------------------------------------------------------------


def build_plugin(config=None):
    """构造已初始化配置的插件实例。"""
    module = load_plugin()
    reset_stubs()
    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(config or {})
    return plugin


def test_normalize_count_snaps_to_supported_tier():
    """配置的抽奖次数会归一化到站点支持的档位。"""
    module = load_plugin()
    plugin = module.CbgLuckyWheel()

    normalize = plugin._CbgLuckyWheel__normalize_count
    assert normalize(10) == 10
    assert normalize(100) == 100
    assert normalize(7) == 10
    assert normalize(150) == 100
    assert normalize("abc") == 100


def test_init_plugin_reads_config():
    """初始化时读取全部配置项。"""
    module = load_plugin()
    reset_stubs()
    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cron": "0 9 * * *",
            "spin_count": 50,
            "rounds": 3,
            "loop_forever": True,
            "min_interval": 1,
            "max_interval": 4,
            "notify_realtime": False,
            "notify_daily": False,
            "daily_time": "22:00",
        }
    )

    assert plugin.get_state() is True
    assert plugin._cron == "0 9 * * *"
    assert plugin._spin_count == 50
    assert plugin._rounds == 3
    assert plugin._loop_forever is True
    assert plugin._min_interval == 1
    assert plugin._max_interval == 4
    assert plugin._notify_realtime is False
    assert plugin._daily_time == "22:00"


def test_get_form_exposes_expected_fields():
    """配置表单包含关键配置项。"""
    module = load_plugin()
    reset_stubs()
    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({})
    form, defaults = plugin.get_form()

    models = collect_models(form)
    for expected in (
        "enabled",
        "notify",
        "onlyonce",
        "cron",
        "spin_count",
        "rounds",
        "loop_forever",
        "stop_on_insufficient",
        "min_interval",
        "max_interval",
        "notify_realtime",
        "notify_daily",
        "daily_time",
        "cookie",
    ):
        assert expected in models, f"缺少配置项 {expected}"

    assert defaults["spin_count"] == 100
    assert defaults["rounds"] == 10


def test_get_service_registers_cron_when_enabled():
    """启用且配置 cron 时注册定时服务。"""
    module = load_plugin()
    reset_stubs()
    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cron": "0 8 * * *"})

    services = plugin.get_service()
    assert len(services) == 1
    assert services[0]["id"].endswith(".Spin")


def test_get_service_returns_empty_when_disabled():
    """未启用时不注册定时服务。"""
    module = load_plugin()
    reset_stubs()
    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": False, "cron": "0 8 * * *"})

    assert plugin.get_service() == []


def test_get_service_ignores_invalid_cron():
    """非法 cron 表达式不会让插件加载失败。"""
    module = load_plugin()
    reset_stubs()
    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cron": "不是 cron"})

    assert plugin.get_service() == []


def test_run_spin_executes_configured_rounds():
    """按配置轮数执行抽奖并累计结果。"""
    module = load_plugin()
    reset_stubs()
    StubSiteOper.sites = {}

    client_stub = load_client_stub()
    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cookie": "c_secure_pass=abc",
            "spin_count": 10,
            "rounds": 2,
            "min_interval": 0,
            "max_interval": 0,
        }
    )
    plugin._CbgLuckyWheel__get_site_cookie = lambda: ""

    original = module.CbgLuckyWheelClient
    module.CbgLuckyWheelClient = client_stub
    try:
        plugin.run_spin()
    finally:
        module.CbgLuckyWheelClient = original

    assert client_stub.calls == [10, 10]
    records = plugin.get_data("history")
    assert len(records) == 2


def test_run_spin_in_loop_forever_batches_history():
    """持续模式把记录攒批写库，不会重复保存。"""
    module = load_plugin()
    reset_stubs()

    class StoppingClient:
        """抽够批次后停用插件的客户端。"""

        calls = []

        def __init__(self, cookie):
            """记录构造入参。"""
            self.cookie = cookie

        def spin(self, count):
            """达到 12 批时停用插件。"""
            client_module = load_client()
            type(self).calls.append(count)
            if len(type(self).calls) >= 12:
                plugin.stop_service()
            return client_module.SpinResult(
                prize_ids=[1, 7], new_magic_point=None, extra_message=""
            )

        def close(self):
            """关闭客户端。"""

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cookie": "c_secure_pass=abc",
            "spin_count": 10,
            "loop_forever": True,
            "min_interval": 0,
            "max_interval": 0,
            "notify": True,
        }
    )
    plugin._CbgLuckyWheel__get_site_cookie = lambda: ""

    original = module.CbgLuckyWheelClient
    module.CbgLuckyWheelClient = StoppingClient
    try:
        plugin.run_spin()
    finally:
        module.CbgLuckyWheelClient = original

    records = plugin.get_data("history")
    # 12 批各写一条，攒批写入不应产生重复
    assert len(records) == len(StoppingClient.calls)
    # 每条记录都应是独立的一批（2 个奖品）
    assert all(len(r["prize_ids"]) == 2 for r in records)


def test_run_spin_stops_on_insufficient_magic():
    """魔力不足时中止循环并推送停止通知。"""
    module = load_plugin()
    reset_stubs()

    class InsufficientClient:
        """模拟魔力不足的客户端。"""

        calls = []

        def __init__(self, cookie):
            """记录构造入参。"""
            self.cookie = cookie

        def spin(self, count):
            """返回魔力不足错误。"""
            type(self).calls.append(count)
            client_module = load_client()
            raise client_module.SpinError("魔力值不足", "insufficient")


        def close(self):
            """关闭客户端。"""

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cookie": "c_secure_pass=abc",
            "spin_count": 100,
            "rounds": 5,
            "stop_on_insufficient": True,
            "notify": True,
        }
    )
    plugin._CbgLuckyWheel__get_site_cookie = lambda: ""

    original = module.CbgLuckyWheelClient
    module.CbgLuckyWheelClient = InsufficientClient
    try:
        plugin.run_spin()
    finally:
        module.CbgLuckyWheelClient = original

    assert InsufficientClient.calls == [100]
    assert plugin.messages
    assert "魔力值不足" in plugin.messages[-1]["text"]


def test_run_spin_stops_when_disabled_midway():
    """插件停用时中止正在运行的循环。"""
    module = load_plugin()
    reset_stubs()

    class StoppingClient:
        """在中途触发插件停用的客户端。"""

        calls = []

        def __init__(self, cookie):
            """记录构造入参。"""
            self.cookie = cookie

        def spin(self, count):
            """第二次抽奖时停用插件。"""
            client_module = load_client()
            type(self).calls.append(count)
            if len(type(self).calls) >= 2:
                plugin.stop_service()
            return client_module.SpinResult(
                prize_ids=[1, 7], new_magic_point=None, extra_message=""
            )


        def close(self):
            """关闭客户端。"""

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cookie": "c_secure_pass=abc",
            "spin_count": 10,
            "rounds": 20,
            "loop_forever": True,
            "min_interval": 0,
            "max_interval": 0,
            "notify": True,
        }
    )
    plugin._CbgLuckyWheel__get_site_cookie = lambda: ""

    original = module.CbgLuckyWheelClient
    module.CbgLuckyWheelClient = StoppingClient
    try:
        plugin.run_spin()
    finally:
        module.CbgLuckyWheelClient = original

    assert len(StoppingClient.calls) < 20
    assert plugin.messages
    assert "停止" in plugin.messages[-1]["text"]


def test_run_spin_without_cookie_notifies_failure():
    """缺少 Cookie 时不发起请求并推送失败通知。"""
    module = load_plugin()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "", "notify": True})
    plugin._CbgLuckyWheel__get_site_cookie = lambda: ""

    plugin.run_spin()

    assert plugin.messages
    assert "Cookie" in plugin.messages[-1]["text"]


def test_hour_report_pushed_for_completed_hour():
    """跨自然小时后推送已结束小时的时报。

    小时键按当前时间往前推，避免测试结果依赖运行环境时区。
    """
    module = load_plugin()
    reset_stubs()
    stats = load_stats()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc", "notify": True})

    past_hour = past_hour_key()
    bucket = stats.HourBucket(past_hour)
    bucket.add([1, 7])
    plugin.save_data("hour_buckets", {past_hour: bucket.to_dict()})

    plugin._CbgLuckyWheel__flush_hour_reports()

    assert plugin.messages
    assert "整点时报" in plugin.messages[-1]["title"]
    assert past_hour in plugin.messages[-1]["text"]


def test_hour_report_skips_current_hour():
    """当前小时尚未结束时不推送，避免把未过完的小时提前归档。"""
    module = load_plugin()
    reset_stubs()
    stats = load_stats()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc", "notify": True})

    current_hour = current_hour_key()
    bucket = stats.HourBucket(current_hour)
    bucket.add([1])
    plugin.save_data("hour_buckets", {current_hour: bucket.to_dict()})

    plugin._CbgLuckyWheel__flush_hour_reports()

    assert plugin.messages == []


def test_hour_report_not_pushed_twice():
    """同一小时归档不会重复推送。"""
    module = load_plugin()
    reset_stubs()
    stats = load_stats()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc", "notify": True})

    past_hour = past_hour_key()
    bucket = stats.HourBucket(past_hour)
    bucket.add([1])
    plugin.save_data("hour_buckets", {past_hour: bucket.to_dict()})

    plugin._CbgLuckyWheel__flush_hour_reports()
    count_after_first = len(plugin.messages)
    plugin._CbgLuckyWheel__flush_hour_reports()

    assert count_after_first == 1
    assert len(plugin.messages) == count_after_first


def test_hour_report_suppressed_when_disabled():
    """关闭整点时报后不再推送小时报告。"""
    module = load_plugin()
    reset_stubs()
    stats = load_stats()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cookie": "c_secure_pass=abc",
            "notify": True,
            "notify_realtime": False,
        }
    )

    bucket = stats.HourBucket(past_hour_key())
    bucket.add([1])
    plugin.save_data("hour_buckets", {past_hour_key(): bucket.to_dict()})

    plugin._CbgLuckyWheel__flush_hour_reports()

    assert plugin.messages == []


def test_daily_report_pushed_after_configured_time():
    """到达配置时刻后推送当天日报。"""
    module = load_plugin()
    reset_stubs()
    stats = load_stats()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cookie": "c_secure_pass=abc",
            "notify": True,
            "notify_daily": True,
            "daily_time": "00:00",
        }
    )

    today = stats.hour_key()
    bucket = stats.HourBucket(today)
    bucket.add([1, 8])
    plugin.save_data("hour_buckets", {today: bucket.to_dict()})

    plugin._CbgLuckyWheel__flush_daily_report()

    assert plugin.messages
    assert "日报" in plugin.messages[-1]["title"]


def test_daily_report_not_pushed_before_configured_time():
    """未到配置时刻不推送日报。"""
    module = load_plugin()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cookie": "c_secure_pass=abc",
            "notify": True,
            "notify_daily": True,
            "daily_time": "23:59",
        }
    )

    plugin._CbgLuckyWheel__flush_daily_report()

    assert plugin.messages == []


def test_daily_report_invalid_time_is_ignored():
    """非法日报时刻不会导致插件异常。"""
    module = load_plugin()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin(
        {
            "enabled": True,
            "cookie": "c_secure_pass=abc",
            "notify": True,
            "notify_daily": True,
            "daily_time": "不是时间",
        }
    )

    plugin._CbgLuckyWheel__flush_daily_report()

    assert plugin.messages == []


def test_get_page_renders_without_error():
    """详情页可正常渲染。"""
    module = load_plugin()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc"})
    plugin._CbgLuckyWheel__get_site_cookie = lambda: ""
    plugin._CbgLuckyWheel__get_user_info = lambda: {
        "username": "tester",
        "bonus": "1,000",
        "upload": "1 TB",
        "download": "2 GB",
        "ratio": "3.5",
        "invite": "1(10)",
        "repair_card": "5",
    }

    page = plugin.get_page()
    assert isinstance(page, list)
    assert page


def test_api_history_returns_envelope():
    """历史接口返回统一响应结构。"""
    module = load_plugin()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc"})

    response = plugin.api_history()
    assert response.success is True
    assert response.data is not None
    assert response.data.total == 0


def test_api_summary_returns_envelope():
    """汇总接口返回统一响应结构。"""
    module = load_plugin()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc"})

    response = plugin.api_summary()
    assert response.success is True
    assert response.data is not None
    assert response.data.buckets == []


def test_cookie_falls_back_to_site_managed_value():
    """配置未填写 Cookie 时回退到站点管理中的 Cookie。"""
    module = load_plugin()
    reset_stubs()

    site = type("Site", (), {"cookie": "c_secure_pass=fromsite"})()
    StubSiteOper.sites = {"cangbao.ge": site}

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({})

    assert plugin._CbgLuckyWheel__get_site_cookie() == "c_secure_pass=fromsite"


def test_history_groups_same_size_batches():
    """同一小时内相同批次的记录合并成一行。"""
    module = load_plugin()
    reset_stubs()

    records = [
        {"time": "2026-12-07 10:00:00", "prize_ids": [1, 7], "magic_gain": 1000},
        {"time": "2026-12-07 10:05:00", "prize_ids": [1, 7], "magic_gain": 1000},
        {"time": "2026-12-07 11:00:00", "prize_ids": [7, 7, 8], "magic_gain": 2000},
    ]

    groups = module.CbgLuckyWheel._CbgLuckyWheel__group_history(records)
    # 两批 2 抽同属 10 点 -> 一组；3 抽在 11 点 -> 另一组
    assert len(groups) == 2
    by_key = {(g["hour"], g["size"]): g for g in groups}
    assert by_key[("2026-12-07 10", 2)]["batches"] == 2
    assert by_key[("2026-12-07 10", 2)]["draws"] == 4
    assert by_key[("2026-12-07 11", 3)]["batches"] == 1
    assert by_key[("2026-12-07 11", 3)]["draws"] == 3

    rows = module.CbgLuckyWheel._CbgLuckyWheel__build_group_rows(groups)
    assert len(rows) == 2
    # 小时倒序：11 点在前
    assert rows[0]["content"][0]["text"] == "2026-12-07 11"
    assert rows[0]["content"][1]["text"] == "3 抽"
    assert rows[1]["content"][0]["text"] == "2026-12-07 10"
    assert rows[1]["content"][1]["text"] == "2 抽"
    assert rows[1]["content"][2]["text"] == 2
    assert rows[1]["content"][3]["text"] == 4
    assert "魔力值1000 x 2" in rows[1]["content"][4]["text"]


def test_history_groups_do_not_collapse_across_hours():
    """跨小时的连续批次不会被合并成一行。"""
    module = load_plugin()
    reset_stubs()

    # 500 批 100 连，每批都在不同分钟、跨 9 个小时
    records = [
        {
            "time": f"2026-12-07 {10 + i // 60:02d}:{i % 60:02d}:00",
            "prize_ids": [1] * 100,
            "magic_gain": 100000,
        }
        for i in range(500)
    ]

    groups = module.CbgLuckyWheel._CbgLuckyWheel__group_history(records)
    # 按小时切成多组，而不是全部塌成一组
    assert len(groups) > 1
    assert {g["hour"] for g in groups} == {
        f"2026-12-07 {hour:02d}" for hour in range(10, 19)
    }


def test_history_group_marks_converted_prizes():
    """分组明细标出折算的奖品。"""
    module = load_plugin()
    reset_stubs()

    records = [
        {
            "time": "2026-12-07 10:00:00",
            "prize_ids": [5, 1],
            "magic_gain": 51000,
            "extra_message": "等级已达标，VIP奖励已自动折算为5万魔力",
        },
    ]

    groups = module.CbgLuckyWheel._CbgLuckyWheel__group_history(records)
    assert groups[0]["converted_count"] == 1

    rows = module.CbgLuckyWheel._CbgLuckyWheel__build_group_rows(groups)
    detail = rows[0]["content"][4]["text"]
    assert "其中 1 个折算为魔力" in detail


def test_history_section_is_collapsible():
    """抽奖记录区域默认折叠。"""
    module = load_plugin()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc"})

    section = module.CbgLuckyWheel._CbgLuckyWheel__build_history_section(
        [{"time": "2026-12-07 10:00:00", "prize_ids": [1, 7], "magic_gain": 1000}]
    )

    assert section["component"] == "VExpansionPanels"
    panel = section["content"][0]
    assert panel["component"] == "VExpansionPanel"
    # 标题里带批次概览
    title_text = str(panel["content"][0])
    assert "抽奖记录" in title_text


def test_hourly_magic_section_lists_each_hour():
    """按小时统计只列魔力值相关列，且按小时倒序。"""
    module = load_plugin()
    stats = load_stats()
    reset_stubs()

    buckets = []
    for hour, rounds in (("2026-12-07 09", 1), ("2026-12-07 10", 2)):
        bucket = stats.HourBucket(hour)
        for _ in range(rounds):
            bucket.add([1, 8], converted=False)
            bucket.add_spent(2 * 2000)
        buckets.append(bucket)

    section = module.CbgLuckyWheel._CbgLuckyWheel__build_hourly_magic_section(buckets)
    assert section["component"] == "VExpansionPanels"
    panel = section["content"][0]
    title = str(panel["content"][0])
    assert "按小时统计" in title

    text_node = next(
        node for node in panel["content"] if node["component"] == "VExpansionPanelText"
    )
    assert isinstance(text_node["content"], list) and text_node["content"]
    table = text_node["content"][0]
    headers = [c["text"] for c in table["content"][0]["content"][0]["content"]]
    assert headers == ["小时", "抽奖次数", "面额收益", "折算获得", "抽奖消耗", "净收益"]

    rows = table["content"][1]["content"]
    assert len(rows) == 2
    # 倒序：10 点在 09 点前面
    assert rows[0]["content"][0]["text"] == "2026-12-07 10"
    # 每轮 1000+2000=3000，两轮面额 6000；无折算；消耗 2*2*2000=8000
    assert rows[0]["content"][2]["text"] == "+6,000"
    assert rows[0]["content"][3]["text"] == "+0"
    assert rows[0]["content"][4]["text"] == "-8,000"
    assert rows[0]["content"][5]["text"] == "-2,000"


def test_hourly_magic_section_counts_converted_magic():
    """按小时统计把站点折算的魔力单列一列，并计入净收益。"""
    module = load_plugin()
    stats = load_stats()
    reset_stubs()

    bucket = stats.HourBucket("2026-12-07 10")
    # 2 个 VIP 折算 10 万，加 1 个魔力值1000
    bucket.add([5, 5, 1], converted=True)
    bucket.add_spent(3 * 2000)

    section = module.CbgLuckyWheel._CbgLuckyWheel__build_hourly_magic_section([bucket])
    table = next(
        node
        for node in section["content"][0]["content"]
        if node["component"] == "VExpansionPanelText"
    )["content"][0]
    row = table["content"][1]["content"][0]["content"]
    assert row[2]["text"] == "+1,000"      # 面额
    assert row[3]["text"] == "+100,000"    # 折算
    assert row[4]["text"] == "-6,000"      # 消耗
    assert row[5]["text"] == "95,000"      # 净收益 = 1000 + 100000 - 6000


def test_hourly_magic_section_empty():
    """没有归档时给出可展开的空态。"""
    module = load_plugin()
    reset_stubs()

    section = module.CbgLuckyWheel._CbgLuckyWheel__build_hourly_magic_section([])
    panel = section["content"][0]
    text_node = next(
        node for node in panel["content"] if node["component"] == "VExpansionPanelText"
    )
    assert isinstance(text_node["content"], list)
    assert text_node["content"][0]["text"] == "暂无数据"


def test_prize_distribution_removed_from_page():
    """详情页不再包含今日/昨日奖品分布模块。"""
    module = load_plugin()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc"})
    plugin._CbgLuckyWheel__get_site_cookie = lambda: ""
    plugin._CbgLuckyWheel__get_user_info = lambda: {k: "" for k in [
        "username", "bonus", "upload", "download", "ratio", "invite", "repair_card"]}

    page = plugin.get_page()
    text = str(page)
    for removed in ("昨日奖品", "今日奖品", "奖品分布"):
        assert removed not in text
    assert "按小时统计" in text


def test_earning_breakdown_splits_magic_sources():
    """收益构成拆出奖品面额、折算与消耗三项。"""
    module = load_plugin()
    stats = load_stats()
    reset_stubs()

    bucket = stats.HourBucket("2026-12-07 10")
    bucket.add([1, 8, 5], converted=True)
    bucket.add_spent(3 * 2000)

    cols = module.CbgLuckyWheel._CbgLuckyWheel__build_earning_breakdown([bucket])
    labels = [col["content"][0]["text"] for col in cols]
    values = [col["content"][1]["text"] for col in cols]
    assert "💎 奖品面额" in labels
    assert "💱 折算获得" in labels
    assert "🎫 抽奖消耗" in labels
    # 面额 1000 + 2000 = 3000，折算 50000，消耗 6000
    assert "+3,000" in values
    assert "+50,000" in values
    assert "-6,000" in values
    assert "47,000" in values


def test_statistics_use_full_hour_buckets_not_truncated_history():
    """抽奖统计来自全量小时归档，不受抽奖明细条数上限影响。"""
    module = load_plugin()
    stats = load_stats()
    reset_stubs()

    plugin = module.CbgLuckyWheel()
    plugin.init_plugin({"enabled": True, "cookie": "c_secure_pass=abc"})

    # 明细只留一条（模拟被上限裁剪），但小时归档记录了两批完整数据
    plugin.save_data(
        "history",
        [{"time": "2026-12-07 11:00:00", "prize_ids": [1], "magic_gain": 1000}],
    )
    bucket = stats.HourBucket("2026-12-07 10")
    bucket.add([1] * 50, converted=False)
    bucket.add([8] * 50, converted=False)
    bucket.add_spent(100 * 2000)
    plugin.save_data("hour_buckets", {"2026-12-07 10": bucket.to_dict()})

    plugin._CbgLuckyWheel__get_site_cookie = lambda: ""
    plugin._CbgLuckyWheel__get_user_info = lambda: {k: "" for k in [
        "username", "bonus", "upload", "download", "ratio", "invite", "repair_card"]}

    cols = module.CbgLuckyWheel._CbgLuckyWheel__build_statistics(
        list(plugin._CbgLuckyWheel__get_buckets().values())
    )
    values = {c["content"][0]["text"]: c["content"][1]["text"] for c in cols}
    # 统计按归档的 100 抽算，而不是明细里的 1 抽
    assert values["🎯 抽奖次数"] == "100"
    assert values["🎫 抽奖消耗"] == "200,000"
    # 面额 50*1000 + 50*2000 = 150,000
    assert values["💰 收益合计"] == "150,000"


def test_history_section_content_is_list():
    """展开区内容必须是数组，否则前端 v-for 遍历 dict 会渲染为空。"""
    module = load_plugin()
    stats = load_stats()
    reset_stubs()

    section = module.CbgLuckyWheel._CbgLuckyWheel__build_history_section(
        [{"time": "2026-12-07 10:00:00", "prize_ids": [1, 7], "magic_gain": 1000}]
    )
    panel_content = section["content"][0]["content"]
    text_node = next(
        node for node in panel_content if node["component"] == "VExpansionPanelText"
    )
    assert isinstance(text_node["content"], list), "VExpansionPanelText.content 必须是数组"
    assert text_node["content"], "展开区内容不能为空"
    # 空记录时也必须是非空数组
    empty = module.CbgLuckyWheel._CbgLuckyWheel__build_history_section([])
    empty_text = next(
        node for node in empty["content"][0]["content"]
        if node["component"] == "VExpansionPanelText"
    )
    assert isinstance(empty_text["content"], list) and empty_text["content"]


def test_session_net_magic_uses_balance_delta():
    """余额差值用于交叉校验，净收益按收益构成计算。"""
    stats = load_stats()

    session = stats.SpinSession()
    session.add([1, 7, 8], 3, magic_after=12592524.4)

    # 单批抽奖没有余额差值可对比
    assert session.balance_delta_total is None
    assert session.estimate_matches_balance() is None
    # 面额推算为 魔力值1000 + 魔力值2000 = 3000
    assert session.magic_gain - session.magic_spent == 3000 - 6000


def test_session_net_magic_from_second_batch_keeps_first_batch():
    """第二批的净收益不会丢失首批收益。"""
    stats = load_stats()

    session = stats.SpinSession()
    session.add([1, 7, 8], 3, magic_after=12592524.4)
    session.add([1, 7, 8], 3, magic_after=12593024.4)

    # 两批合计 6 抽，面额 6000，消耗 12000
    assert session.draw_count == 6
    assert session.magic_gain == 6000
    assert session.magic_spent == 12000
    assert session.net_magic == 6000 - 12000
    # 余额差值用于交叉校验，不参与净收益计算
    assert session.balance_delta_total == 500


def test_session_estimate_includes_vip_conversion():
    """估算口径同样计入 VIP 折算的魔力值。"""
    stats = load_stats()
    constants = load_constants()

    session = stats.SpinSession()
    # 2 个 VIP 被折算为 5 万魔力，加上 1 个魔力值1000
    session.add(
        [5, 5, 1, 7],
        4,
        magic_after=12592524.4,
        extra_message="等级已达标，VIP奖励已自动折算为5万魔力",
    )

    assert constants.is_vip_converted("等级已达标，VIP奖励已自动折算为5万魔力") is True
    # 折算收益 2 x 50000 + 面额 1000
    assert session.magic_gain == 101000
    assert session.net_magic == 101000 - 8000


def test_session_estimate_without_conversion_excludes_vip():
    """站点未说明折算时，估算口径不计 VIP 折算。"""
    stats = load_stats()

    session = stats.SpinSession()
    session.add([5, 5, 1, 7], 4, magic_after=12592524.4, extra_message="")

    assert session.magic_gain == 1000
    assert session.net_magic == 1000 - 8000


def test_session_estimate_matches_balance_delta():
    """估算口径与站点余额差值一致时可通过交叉校验。"""
    stats = load_stats()

    session = stats.SpinSession()
    # 一批抽中 2 个 VIP（折算 10 万）与 1 个魔力值1000，消耗 4 抽
    session.add(
        [5, 5, 1, 7],
        4,
        magic_after=101000.0,
        extra_message="等级已达标，VIP奖励已自动折算为5万魔力",
    )
    session.add(
        [7, 7, 7, 7],
        4,
        magic_after=93000.0,
        extra_message="等级已达标，VIP奖励已自动折算为5万魔力",
    )

    # 估算：101000 - 16000（两批各 4 抽） = 85000
    assert session.net_magic == 85000
    # 余额差值：93000 - 101000 = -8000（第二批抽到 4 个谢谢参与，只消耗不赚）
    assert session.balance_delta_total == -8000
    assert session.estimate_matches_balance() is False


def test_real_world_batch_matches_expected_net_gain():
    """真实站点样本：100 连抽含 8 个 VIP 折算，净收益为 +250,000。"""
    stats = load_stats()

    # 用户提供的真实 prize_ids（100 个）
    prize_ids = [
        6, 7, 1, 6, 8, 2, 1, 2, 5, 7, 8, 8, 3, 1, 4, 8, 6, 5, 2, 8,
        8, 2, 1, 4, 4, 7, 1, 2, 1, 8, 7, 8, 8, 5, 2, 4, 3, 7, 3, 8,
        1, 3, 5, 8, 1, 10, 7, 1, 2, 3, 10, 4, 8, 7, 10, 2, 1, 2, 2, 3,
        1, 2, 1, 7, 1, 3, 1, 3, 6, 10, 1, 1, 2, 1, 5, 2, 3, 5, 10, 4,
        5, 10, 7, 2, 8, 2, 1, 6, 6, 3, 5, 4, 7, 3, 8, 3, 8, 6, 2, 8,
    ]
    assert len(prize_ids) == 100

    session = stats.SpinSession()
    session.add(
        prize_ids,
        100,
        time_str="2026-12-07 15:54:23",
        magic_after=12592524.4,
        extra_message="等级已达标，VIP奖励已自动折算为5万魔力",
    )

    assert session.draw_count == 100
    assert session.win_count == 90
    # 面额 50000 + VIP 折算 8 x 50000 = 450000
    assert session.magic_gain == 450000
    assert session.magic_spent == 200000
    # 真实净收益 = -200000 + 50000 + 400000 = +250000
    assert session.net_magic == 250000


def test_hour_bucket_accumulates_across_batches():
    """小时归档把同一小时内多批抽奖的收益累加。"""
    stats = load_stats()

    bucket = stats.HourBucket("2026-12-07 15")
    bucket.add([1, 7, 8])
    bucket.add_spent(3 * 2000)
    bucket.add([5, 5], converted=True)
    bucket.add_spent(2 * 2000)

    summary = stats.summarize_bucket(bucket)
    assert summary["draw_count"] == 5
    assert summary["magic_spent"] == 10000
    # 面额 1000 + 2000 + VIP 折算 2 x 50000 = 103000
    assert summary["magic_gain"] == 103000
    assert summary["net_magic"] == 103000 - 10000


def test_hour_bucket_estimate_includes_vip_conversion():
    """小时归档的估算收益同样计入 VIP 折算。"""
    stats = load_stats()

    bucket = stats.HourBucket("2026-12-07 15")
    bucket.add([5, 5, 1], converted=True)
    bucket.add_spent(3 * 2000)

    summary = stats.summarize_bucket(bucket)
    assert summary["magic_gain"] == 101000
    assert summary["net_magic"] == 101000 - 6000


def test_report_shows_converted_prizes():
    """报告中标出被站点折算的奖品与折算金额。"""
    stats = load_stats()
    notify = load_notify()

    session = stats.SpinSession()
    session.add(
        [5, 5, 1, 7],
        4,
        magic_after=12592524.4,
        extra_message="等级已达标，VIP奖励已自动折算为5万魔力",
    )

    text = notify.build_task_report(session)
    # 单独的折算收益行
    assert "其中折算获得：2 个奖品被折算为 100,000 魔力" in text
    # 奖品分布里标注折算
    assert "VIP(7天) x 2（其中 2 个折算为 100,000 魔力）" in text
    # 未折算的奖品不带标注
    assert "魔力值1000 x 1" in text


def test_report_without_conversion_has_no_converted_line():
    """没有折算时报告不出现折算行。"""
    stats = load_stats()
    notify = load_notify()

    session = stats.SpinSession()
    session.add([1, 7], 2, magic_after=12592524.4)

    text = notify.build_task_report(session)
    assert "折算获得" not in text
    assert "魔力值1000 x 1" in text


def test_hour_report_shows_conversion():
    """整点报告同样标出折算。"""
    stats = load_stats()
    notify = load_notify()

    bucket = stats.HourBucket("2026-12-07 15")
    bucket.add([5, 5], converted=True)
    bucket.add_spent(2 * 2000)

    text = notify.build_hour_report(bucket)
    assert "其中折算获得：2 个奖品被折算为 100,000 魔力" in text
    assert "VIP(7天) x 2（其中 2 个折算为 100,000 魔力）" in text


def test_prize_stat_tracks_conversion_separately():
    """奖品统计区分折算次数与折算金额。"""
    stats = load_stats()

    bucket = stats.HourBucket("2026-12-07 15")
    bucket.add([5, 5, 1], converted=True)
    bucket.add_spent(3 * 2000)

    stat = bucket.prizes["VIP(7天)"]
    assert stat.count == 2
    assert stat.converted_count == 2
    assert stat.converted_magic == 100000
    assert stat.magic == 0

    summary = stats.summarize_bucket(bucket)
    assert summary["converted_count"] == 2
    assert summary["converted_magic"] == 100000


def test_prize_stat_roundtrips_conversion():
    """奖品统计的折算信息可无损持久化。"""
    stats = load_stats()

    bucket = stats.HourBucket("2026-12-07 15")
    bucket.add([5, 5], converted=True)

    restored = stats.HourBucket.from_dict(bucket.to_dict())
    stat = restored.prizes["VIP(7天)"]
    assert stat.count == 2
    assert stat.converted_count == 2
    assert stat.converted_magic == 100000


# ----------------------------------------------------------------------
# 测试辅助
# ----------------------------------------------------------------------


def collect_models(node):
    """递归收集表单中的所有 model 名称。"""
    models = set()
    if isinstance(node, dict):
        props = node.get("props")
        if isinstance(props, dict) and "model" in props:
            models.add(props["model"])
        for value in node.values():
            models |= collect_models(value)
    elif isinstance(node, list):
        for item in node:
            models |= collect_models(item)
    return models


def load_constants():
    """加载常量模块。"""
    from conftest import load_submodule

    return load_submodule("constants")


def current_hour_key():
    """返回当前自然小时的小时键。"""
    return datetime.now().strftime("%Y-%m-%d %H")


def past_hour_key(hours_ago: int = 3):
    """返回若干小时前的小时键，用于构造已经结束的自然小时。"""
    return (datetime.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H")


def load_stats():
    """加载统计模块。"""
    from conftest import load_submodule

    return load_submodule("stats")


def load_notify():
    """加载通知模块。"""
    from conftest import load_submodule

    return load_submodule("notify")


def load_client():
    """加载客户端模块。"""
    from conftest import load_submodule

    return load_submodule("client")


def load_plugin():
    """加载插件主模块。"""
    from conftest import load_plugin as _load

    return _load()


def load_client_stub():
    """构造一个记录调用次数的客户端桩件。"""
    client_module = load_client()

    class RecordingClient:
        """记录抽奖调用的客户端。"""

        calls = []

        def __init__(self, cookie):
            """记录构造入参。"""
            self.cookie = cookie

        def spin(self, count):
            """返回固定的奖品列表。"""
            type(self).calls.append(count)
            return client_module.SpinResult(
                prize_ids=[1, 7, 8],
                new_magic_point=None,
                extra_message="",
            )


        def fetch_user_info(self):
            """返回空账户信息。"""
            return {}

        def close(self):
            """关闭客户端。"""

    return RecordingClient
