"""前端 assets/index.html 的静态约束测试（不启浏览器、不联网，几十毫秒跑完）。

跑法（仓库根目录）：
    python -m pytest tests -q
    python tests/test_frontend_index.py

守的是审查里最容易静默回退的几条：
- 存储型 XSS：场景 meta 拼进 innerHTML 之前必须整段 esc()；
- 请求超时：api() 必须带 AbortController，否则一次挂死的 /api/state 会让轮询永久停摆；
- 轮询旗标必须在 finally 里复位，且带失败退避；
- 界面不能引用外部 CDN / 字体（程序要在离线机器上跑）；
- toast 不能回显完整 token。
"""
from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
INDEX = ROOT / "assets" / "index.html"


def _scripts(html: str) -> list[str]:
    return re.findall(r"<script>(.*?)</script>", html, re.S)


class FrontendStaticTest(unittest.TestCase):
    def setUp(self) -> None:
        self.html = INDEX.read_text(encoding="utf-8")

    def test_inline_scripts_pass_node_check(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("没有 node，跳过内联脚本语法检查")
        for i, src in enumerate(_scripts(self.html), 1):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
                fh.write(src)
                tmp = pathlib.Path(fh.name)
            try:
                proc = subprocess.run([node, "--check", str(tmp)], capture_output=True, text=True, timeout=120)
                self.assertEqual(proc.returncode, 0, f"第 {i} 段内联脚本语法错误：{proc.stderr}")
            finally:
                tmp.unlink(missing_ok=True)

    def test_scene_meta_escaped_before_innerhtml(self) -> None:
        # exit 来自订阅里的节点名，可以带 HTML；只要 join 之后不是整体 esc()，
        # 打开「场景」页就会执行任意脚本（同源可调 /api/quit）。
        self.assertIn("esc(meta.join(' · '))", self.html)
        self.assertIsNone(re.search(r"(?<!esc\()meta\.join\(", self.html), "meta.join 必须整体走 esc()")

    def test_api_has_abort_controller(self) -> None:
        self.assertIn("new AbortController()", self.html)
        self.assertIn("E_TIMEOUT", self.html)
        self.assertIn("请求超时，内核可能没响应", self.html)

    def test_refresh_resets_polling_flag_in_finally(self) -> None:
        # 旗标在 await 之前置位，就必须在 finally 复位；否则一次超时 = 面板永久停更。
        m = re.search(r"async function refresh\(\) \{([\s\S]*?)\n\}", self.html)
        self.assertIsNotNone(m, "找不到 refresh()")
        body = m.group(1)
        self.assertIn("polling = true;", body)
        self.assertIn("} finally {", body)
        self.assertIn("polling = false;", body)
        self.assertIn("pollFails += 1;", body)
        self.assertIn("visibilitychange", self.html)
        self.assertIn("POLL_MAX", self.html)

    def test_progress_bars_wired(self) -> None:
        # 进度条必须挂在按钮下面，且轮询在有任务时提速；
        # 只写「进度条」不接线的话，界面看起来在动其实永远 0%。
        for bar in ('id="progHome"', 'id="prog"', 'id="progPurity"', 'id="progSpeed"', 'id="progUpd"'):
            self.assertIn(bar, self.html, "缺少进度条 " + bar)
        self.assertIn("function renderProgs()", self.html)
        self.assertIn("renderProgs();", self.html)
        self.assertIn("PROG_BARS", self.html)
        # 有进度时 700ms 一轮，没进度才回 1800ms
        self.assertIn("if (S && S.progress && S.progress.kind) return 700;", self.html)
        # 百分比要写进 <b>，不能只靠一条宽度
        self.assertIn("lab.textContent = pct + '%'", self.html)

    def test_no_external_assets(self) -> None:
        refs = re.findall(r'(?:src|href)="([^"]+)"', self.html)
        bad = [u for u in refs if u.startswith(("http://", "https://", "//"))]
        self.assertEqual(bad, [], f"发现外部引用：{bad}")

    def test_token_never_echoed_to_toast(self) -> None:
        self.assertNotIn("token 是：", self.html)
        self.assertIn("data/settings.json", self.html)




class FrontendIATest(unittest.TestCase):
    """信息架构守卫：五页、问题入口、网格跨度。

    界面重排最容易「改着改着又长回七页」「问题入口变成死按钮」，所以这几条留成静态断言。
    """

    def setUp(self) -> None:
        self.html = INDEX.read_text(encoding="utf-8")

    def test_six_views_only(self) -> None:
        # 1.4.0：按用户任务重排 —— 节点（含订阅）/ 分流（模块 + 直连白名单）独立成页，
        # 工具页拆散（解析/OCR/校园网进设置，GitHub 进修复）。旧页名只能靠别名跳转。
        views = re.findall(r'data-view="([a-z]+)"', self.html)
        self.assertEqual(views, ["home", "speed", "rules", "ai", "fix", "settings"])
        for dead in ("view-nodes", "view-scenes", "view-subs", "view-tools"):
            self.assertNotIn('id="' + dead + '"', self.html, "旧页面还留着：" + dead)

    def test_ai_page_wired(self) -> None:
        self.assertIn('id="view-ai"', self.html)
        self.assertIn('id="aeBody"', self.html)
        self.assertIn('id="aePills"', self.html)
        for act in ("ae-probe", "ae-apply", "ae-clear"):
            self.assertIn('data-act="' + act + '"', self.html)
            self.assertIn("a === '" + act + "'", self.html)
        self.assertIn("function renderAIPage()", self.html)
        for route in ("/api/aienv/status", "/api/aienv/probe", "/api/aienv/apply", "/api/aienv/clear"):
            self.assertIn(route, self.html)
        # 旧别名里不能再有 ai，否则 AI 页永远打不开
        self.assertNotIn("ai: 'tools'", self.html)

    def test_problem_entries_wired(self) -> None:
        for act in ("go-offline", "go-site", "go-slow"):
            self.assertIn('data-act="' + act + '"', self.html)
            self.assertIn("a === '" + act + "'", self.html)
        self.assertIn("function goProblem(kind)", self.html)

    def test_grid_spans_declared(self) -> None:
        used = set(re.findall(r'class="card (c[0-9]+)"', self.html))
        self.assertTrue(used, "没有卡片用网格跨度，说明还是单列堆叠")
        for cls in sorted(used):
            self.assertIn(".grid > ." + cls + "{grid-column:span", self.html, "缺网格规则：" + cls)

    def test_legacy_view_links_aliased(self) -> None:
        self.assertIn("var VIEW_ALIAS", self.html)
        for old in ("nodes", "scenes", "subs", "tools"):
            self.assertIn(old + ":", self.html)

    def test_ui_regressions_140(self) -> None:
        # 1.4.0 整理时修掉的几处，防止改回去
        self.assertIn(".banner[hidden]{display:none}", self.html, "banner 的 display:flex 会盖掉 hidden")
        self.assertIn("window.scrollTo(0, 0)", self.html, "换页要回到顶部")
        self.assertIn("t.closest('.chip[data-reg]')", self.html, "地区筛选只能响应地区芯片")
        self.assertIn("function plain(s)", self.html, "节点名展示前要去掉国旗 emoji")
        self.assertIn("a === 'nodes-all'", self.html)
        self.assertIn('data-act="nodes-all"', self.html)
        self.assertRegex(self.html, r"if \(!on && !\(await ask\('断开连接'", "断开连接要先确认")
class FrontendUsability143Test(unittest.TestCase):
    """1.4.3 操作逻辑：要用户动手的事收到概览、查网站给结论和下一步、须知不再每版重弹。"""

    def setUp(self) -> None:
        self.html = INDEX.read_text(encoding="utf-8")

    def test_attention_card_wired(self):
        self.assertIn('id="attnCard"', self.html)
        self.assertIn("function attnItems()", self.html)
        self.assertIn("renderAttn();", self.html)
        self.assertIn("a === 'attn'", self.html)
        # 每个 k 都要在 attnGo 里有去处，否则按钮点了没反应
        keys = set(re.findall(r"lv: '(?:bad|warn|info)', k: '([a-z]+)'", self.html))
        self.assertTrue(keys)
        body = re.search(r"function attnGo\(k\) \{([\s\S]*?)\n\}", self.html).group(1)
        for k in keys:
            self.assertIn("k === '" + k + "'", body, "attnGo 缺分支：" + k)

    def test_site_check_offers_next_step(self):
        self.assertIn('data-act="dg-direct"', self.html)
        self.assertIn("a === 'dg-direct'", self.html)
        self.assertIn('data-act="go-speed"', self.html)
        self.assertIn("a === 'go-speed'", self.html)
        self.assertIn('class="verdict"', self.html)

    def test_agreement_not_tied_to_app_version(self):
        self.assertNotIn("S.agreed !== S.ui", self.html)
        self.assertIn("var AGREE_REV", self.html)
        self.assertIn("{ version: AGREE_REV }", self.html)

    def test_update_card_shows_running_version(self):
        self.assertIn("'已是最新版本 v' + esc(S.ver || u.latest)", self.html)

    def test_ocr_absent_is_not_an_error(self):
        self.assertIn("o.installed === false", self.html)
        self.assertIn("未安装", self.html)


class FrontendVisual15Test(unittest.TestCase):
    """1.5 视觉重做：概览先回答「连上没有、走哪个节点」，开关就在旁边；样式表只有一层。"""

    def setUp(self) -> None:
        self.html = INDEX.read_text(encoding="utf-8")
        self.css = self.html[self.html.index("<style>"):self.html.index("</style>")]

    def test_connection_card_on_home(self):
        home = self.html[self.html.index('id="view-home"'):self.html.index('id="view-speed"')]
        for i in ('id="connCard"', 'id="connState"', 'id="connDesc"', 'id="heroPower"', 'id="curName"', 'id="curCC"', 'id="spark"'):
            self.assertIn(i, home, "概览缺 " + i)
        # 连接卡要在指标和「需要你处理」前面：第一眼先看到它
        self.assertLess(home.index('id="connCard"'), home.index('class="hero"'))
        self.assertLess(home.index('id="connCard"'), home.index('id="attnCard"'))
        self.assertIn("renderConn();", self.html)

    def test_hero_power_shares_confirm(self):
        # 概览的「断开」和侧栏的「断开连接」走同一段逻辑，同样要先确认
        self.assertIn("t.closest('#btnPower, #heroPower')", self.html)
        self.assertNotIn("t.closest('#btnPower').dataset.on", self.html)

    def test_speed_history_sampled_every_poll(self):
        top = re.search(r"function renderTop\(\) \{([\s\S]*?)\n\}", self.html).group(1)
        self.assertIn("sparkPush(S.traffic);", top, "速率采样要放在每次轮询都跑的 renderTop 里")
        self.assertIn("sparkDraw();", self.html)

    def test_single_stylesheet_layer(self):
        # 以前 :root 之后又叠了「1.4.0 界面整理」一层覆盖；现在每个变量只定义一套（浅 / 深 / 跟随系统深）
        self.assertEqual(self.css.count(":root{"), 1)
        self.assertNotIn("1.4.0 界面整理", self.css)
        self.assertEqual(len(re.findall(r"(?m)^\.btn\{", self.css)), 1, ".btn 基础样式只该写一次")

    def test_no_hardcoded_light_yellow(self):
        # #e6c88a 只在深色底上看得清，浅色主题下几乎看不见
        self.assertNotIn("#e6c88a", self.html)

    def test_hidden_not_overridden(self):
        # 自己写了 display 的元素要补 [hidden]，不然 hidden 属性失效
        for sel in (".banner[hidden]", ".attn-card[hidden]", ".modal[hidden]", ".pbar[hidden]", ".cc[hidden]"):
            self.assertIn(sel + "{display:none}", self.css)


if __name__ == "__main__":
    unittest.main()
