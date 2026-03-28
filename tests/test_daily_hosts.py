from newsbot.generate import daily_hosts as daily_hosts_module
from tests.factories import make_daily_report


def test_select_daily_host_pair_uses_report_edition():
    assert daily_hosts_module.select_daily_host_pair("morning").pair_id == "morning"
    assert daily_hosts_module.select_daily_host_pair("evening").pair_id == "evening"


def test_get_daily_host_pair_accepts_legacy_aliases():
    assert daily_hosts_module.get_daily_host_pair("primary").pair_id == "evening"
    assert daily_hosts_module.get_daily_host_pair("backup").pair_id == "morning"


def test_resolve_report_host_pair_prefers_persisted_pair_id():
    report = make_daily_report(
        categories_json='{"audio_hosts": {"pair_id": "backup", "label": "大伟 · 志远"}}'
    )

    pair = daily_hosts_module.resolve_report_host_pair(report)

    assert pair.pair_id == "morning"


def test_evening_host_guidance_uses_canonical_backgrounds():
    pair = daily_hosts_module.get_daily_host_pair("evening")

    guidance = daily_hosts_module.build_host_guidance(pair)

    assert "中文内容编辑和音频制作人，在芬兰生活7年" in guidance
    assert "护理与生活服务从业者，在芬兰生活5年" in guidance
    assert "背景线索：只在真的有助于解释新闻时" in guidance
    assert "长期整理本地新闻、政策和公共信息" in guidance
    assert "熟悉医院、老人照护、康复和家庭压力" in guidance
    assert "不要反复提醒听众自己的职业或在芬兰住了几年" in guidance


def test_morning_host_guidance_uses_canonical_backgrounds():
    pair = daily_hosts_module.get_daily_host_pair("morning")

    guidance = daily_hosts_module.build_host_guidance(pair)

    assert "公共政策分析师，在芬兰定居10年" in guidance
    assert "现为自由撰稿人" in guidance
    assert "两人是认识多年的老朋友，不用客套" in guidance
