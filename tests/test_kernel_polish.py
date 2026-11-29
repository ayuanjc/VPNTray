"""启动前配置自检（kernel._polish_config）的行为约定。

背景：config.yaml 会被本机其它脚本/客户端改写，带着指向已下线节点的规则。
mihomo 对 rules 的策略名严格校验，一条悬空就整份 fatal —— 用户看到的是
「所有节点全挂」。这层自检负责在内核启动前把这种文件修回来。
"""
from __future__ import annotations

import yaml
import pytest

from vpntray import configgen, kernel


def _cfg(rules=None, listeners=None):
    return {
        "mixed-port": 7891,
        "proxies": [{"name": "🇯🇵日本01", "type": "trojan", "server": "a", "port": 1, "password": "x"}],
        "proxy-groups": [
            {"name": "🚀节点选择", "type": "select", "proxies": ["🇯🇵日本01", "DIRECT"]},
            {"name": "🐟漏网之鱼", "type": "select", "proxies": ["🚀节点选择", "DIRECT"]},
        ],
        "rules": rules if rules is not None else ["MATCH,🐟漏网之鱼"],
    }


@pytest.fixture()
def cfgfile(tmp_path, monkeypatch):
    p = tmp_path / "config.yaml"

    def write(obj):
        p.write_text(yaml.safe_dump(obj, allow_unicode=True, sort_keys=False),
                     encoding="utf-8")
        return p

    monkeypatch.setattr(kernel, "CONFIG", p)
    monkeypatch.setattr(configgen, "CONFIG", p)
    return write


def test_clean_config_untouched(cfgfile):
    p = cfgfile(_cfg())
    before = p.read_text(encoding="utf-8")
    assert kernel._polish_config({"main_group": "🚀节点选择"}) is False
    assert p.read_text(encoding="utf-8") == before


def test_dangling_rule_rewired_to_main(cfgfile):
    p = cfgfile(_cfg(rules=["DOMAIN-SUFFIX,claude.ai,🇺🇸|美国-家宽 01 5倍消耗",
                            "MATCH,🐟漏网之鱼"]))
    assert kernel._polish_config({"main_group": "🚀节点选择"}) is True
    cfg = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert cfg["rules"][0] == "DOMAIN-SUFFIX,claude.ai,🚀节点选择"
    assert cfg["rules"][1] == "MATCH,🐟漏网之鱼"


def test_dangling_listener_rewired(cfgfile):
    cfg = _cfg()
    cfg["listeners"] = [{"name": "us-chrome", "type": "mixed", "port": 7893,
                         "proxy": "🇺🇸|美国-家宽 01 5倍消耗"}]
    p = cfgfile(cfg)
    assert kernel._polish_config({"main_group": "🚀节点选择"}) is True
    out = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert out["listeners"][0]["proxy"] == "🚀节点选择"


def test_picks_first_select_when_settings_missing_main(cfgfile):
    p = cfgfile(_cfg(rules=["DOMAIN-SUFFIX,x.com,不存在-节点", "MATCH,DIRECT"]))
    assert kernel._polish_config({}) is True
    out = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert out["rules"][0] == "DOMAIN-SUFFIX,x.com,🚀节点选择"


def test_missing_file_is_noop(cfgfile, tmp_path):
    kernel.CONFIG  # patched to tmp_path/config.yaml which does not exist
    assert kernel._polish_config({"main_group": "🚀节点选择"}) is False


def test_non_dict_yaml_is_noop(cfgfile):
    p = cfgfile({})
    p.write_text("- a\n- b\n", encoding="utf-8")
    assert kernel._polish_config({"main_group": "🚀节点选择"}) is False


def test_no_leftover_tmp_file(cfgfile, tmp_path):
    cfgfile(_cfg(rules=["DOMAIN-SUFFIX,x.com,不存在", "MATCH,DIRECT"]))
    kernel._polish_config({"main_group": "🚀节点选择"})
    assert not (tmp_path / "config.yaml.polish").exists()
