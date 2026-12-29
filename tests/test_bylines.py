"""Local synthetic tests. Do not open a client or access the network."""
from __future__ import annotations

from types import SimpleNamespace
from unittest import TestCase, main
from articles import Article, Part
from bylines import FIELDS, body_from_text, credit_value, credited_editor, extract, has_body, text_article


def make(text="", *, header="", metadata="", account="示例新闻"):
    article = Article("测试文章", account, "https://mp.weixin.qq.com/s/TestExample",
                      "2026-12-28", [Part("text", text)])
    article.byline_raw = header
    article.metadata_author = metadata
    return article


class AttributionTests(TestCase):
    def test_footer_names_not_authors(self):
        c = extract(make("新华社\n一篇报道。\n本期编辑 周迹"))
        self.assertEqual((c["editor"], c["raw"]), ("周迹", "本期编辑 周迹"))
        self.assertEqual((c["source_hint"], c["source"], c["author"]), ("新华社", "", ""))
        self.assertEqual(set(c), set(FIELDS))

    def test_outlet_reporters_and_aliases(self):
        a = make("澎湃新闻记者 云舟 梅子\n新闻正文。\n本期编辑 | 小鱼7号")
        c = extract(a)
        self.assertEqual((c["reporter"], c["editor"], c["author"]), ("云舟 梅子", "小鱼7号", ""))
        self.assertEqual(c["raw"], "澎湃新闻记者 云舟 梅子\n本期编辑 | 小鱼7号")
        self.assertEqual(c["source"], "")

    def test_multiple_roles_on_one_line(self):
        line = "撰文：云海　记者 张四、李一　编辑丨年年 责任编辑：雨天 校对：东东"
        c = extract(make(line))
        self.assertEqual((c["author"], c["reporter"], c["editor"], c["responsible_editor"],
                          c["proofreader"]), ("云海", "张四、李一", "年年", "雨天", "东东"))
        self.assertEqual(c["raw"], line)

    def test_unlabelled_header_never_overrides_explicit_author(self):
        c = extract(make("撰稿人：花生\n内容\n校对 王小花", header="小北", metadata="外部署名"))
        self.assertEqual(c["author"], "花生")
        self.assertEqual(c["metadata_author"], "外部署名")
        self.assertIn("小北", c["raw"])
        self.assertNotIn("外部署名", c["raw"])

    def test_header_is_independent_of_metadata(self):
        a = make("一段话", header="蓝天", metadata="示例新闻")
        c = extract(a)
        self.assertEqual((c["author"], c["metadata_author"], c["raw"]), ("蓝天", "", "蓝天"))
        c = extract(make("另一段话", header="示例 新闻", metadata="露珠"))
        self.assertEqual((c["author"], c["metadata_author"], c["raw"]), ("", "露珠", ""))
        c = extract(make("新文章", header="原创  示 例新闻", metadata="示例新闻"))
        self.assertFalse(any(c.values()))

    def test_labelled_header_carries_roles(self):
        c = extract(make("文稿。", header="原创 澎湃新闻记者 张三\n责任编辑：小派"))
        self.assertEqual((c["reporter"], c["responsible_editor"], c["author"]), ("张三", "小派", ""))
        self.assertIn("澎湃新闻记者 张三", c["raw"])

    def test_author_and_source_stay_distinct(self):
        c = extract(make("本文来源：央视新闻\n通稿\n编辑 / 甲乙", header="作者：小夏"))
        self.assertEqual((c["author"], c["source"], c["editor"]), ("小夏", "央视新闻", "甲乙"))
        self.assertFalse(c["source_hint"])

    def test_compound_roles_and_space_after_publisher(self):
        c = extract(make("澎湃新闻 高级记者 小兰\n正文。\n本期执行编辑：小冷"))
        self.assertEqual((c["reporter"], c["editor"]), ("小兰", "小冷"))

    def test_preserve_unknown_role_without_guessing_identity(self):
        c = extract(make("正文内容", header="统筹：春日\n特约评论员 原野"))
        self.assertEqual(c["raw"], "统筹：春日\n特约评论员 原野")
        self.assertFalse(c["author"] or c["editor"] or c["reporter"])

    def test_no_navigation_promos(self):
        for value in ("编辑：今日推荐", "编辑：小余    文章分享到此", "编辑：请点阅读原文"):
            self.assertFalse(extract(make(value))["editor"])

    def test_multiword_english_name_preserved(self):
        c = extract(make("文 / Jamie O’Neil\n内容。"))
        self.assertEqual(c["author"], "Jamie O’Neil")

    def test_split_credit(self):
        c = extract(make("来源\n新华社\n内容\n本期编辑：\n小熊", header="记者：\n小树"))
        self.assertEqual((c["source"], c["editor"], c["reporter"], c["author"]), ("新华社", "小熊", "小树", ""))
        self.assertIn("记者：\n小树", c["raw"])

    def test_unsegmented_body_edges(self):
        text = "作者：冬风  " + "大段内容。" * 3000 + "本期编辑 甲乙　校对：桃桃"
        c = extract(make(text))
        self.assertEqual((c["author"], c["editor"], c["proofreader"]), ("冬风", "甲乙", "桃桃"))
        self.assertNotIn("大段内容", c["raw"])

    def test_no_unlabelled_prose(self):
        for text in ["来源于新闻报道", "一位受访者告诉 记者 王某", "编辑部发言", "记者 张三告诉记者，情况属实。",
                     "记者 张三在接受采访时称", "记者 张一说", "记者 注意到，这里有很多人", "撰文 是沟通的重要方式",
                     "作者：未知", "校对：2026", "本期编辑：", "记者发布会", "稿件来源于记者采访",
                     "本文关注编辑、记者与媒体的关系。", "来源：请关注公众号", "编辑：点击查看全文",
                     "某报记者 张玉表示，消息真切。", "作者：某人提到的一句引文。"]:
            with self.subTest(text=text):
                self.assertFalse(any(extract(make(text)).values()))

    def test_no_captions_quotes_or_image_alt(self):
        a = make()
        a.parts = [Part("image", "https://example.invalid/image.jpg", "作者 假名"), Part("quote", "编辑：示例"),
                   Part("caption", "记者：摄影"), Part("heading", "来源：标题"), Part("text", "这才是正文。")]
        self.assertFalse(any(extract(a).values()))

    def test_no_byline_from_middle_paragraphs(self):
        content = "\n".join(["开头。"] * 12 + ["编辑：假名"] + ["结尾。"] * 12)
        self.assertFalse(any(extract(make(content)).values()))

    def test_exact_repetitions_only(self):
        c = extract(make("作者：小飞\n作者：小飞\n作者：小 飞\n作者：飞飞"))
        self.assertEqual(c["author"], "小飞；小 飞；飞飞")
        self.assertEqual(c["raw"].count("作者：小飞"), 1)

    def test_legacy_body_only(self):
        c = extract(SimpleNamespace(body="一篇文章。\n本期编辑：星星"))
        self.assertEqual(c["editor"], "星星")
        self.assertFalse(any(extract(SimpleNamespace()).values()))


class EligibilityTests(TestCase):
    def test_missing_values_are_not_names(self):
        for token in ("未标注", "未知", "未标明", "未识别", "无署名", "暂无署名", "无", "未 显示",
                      "未注明", "N/A", "-", "—", "未提供", "不详", "UNKNOWN", "未\u200b署名"):
            with self.subTest(token=token):
                a = make("消息。\n本期编辑 " + token, header=token, metadata=token)
                c = extract(a)
                self.assertFalse(credited_editor(c) or c["author"] or c["metadata_author"])
                self.assertFalse(credited_editor({"editor": token, "responsible_editor": token}))
                self.assertTrue(has_body(a.body, c))

    def test_editor_display_and_recovered_credits(self):
        c = {"editor": "未标注；星 星、月亮；未知", "responsible_editor": "云朵", "raw": "编辑 未标注"}
        self.assertEqual(credited_editor(c), "星 星、月亮")
        self.assertEqual(credit_value(c, "responsible_editor"), "云朵")
        self.assertEqual(credit_value(c, "raw"), c["raw"])
        c["editor"] = "未识别"
        self.assertEqual(credited_editor(c), "云朵")
        for empty in (None, {}, {"editor": None}, {"editor": 10}):
            self.assertEqual(credited_editor(empty), "")

    def test_placeholders_and_standalone_credits_are_not_a_body(self):
        for text in ("", " \n\u200b", "[此处配图未能保存]", "（此处配图未能保存）\n本期编辑 周某",
                     "本期编辑 周某", "记者 云飞\n责任编辑：张四", "作者：明月　校对：星星",
                     "新华社\n编辑：小白", "来源\n新华社\n本期编辑：\n小熊",
                     "编辑 未标注　校对 张三", "本期编辑：未标明，校对：未标注",
                     "作者：未知 记者：秋月", "本期编辑 小明　校对 未显示",
                     "本期编辑：\n未标明", "[此处配图未能保存]\n本期编辑 未标注"):
            with self.subTest(text=text):
                a = make(text)
                c = extract(a)
                self.assertFalse(has_body(a.body, c))
                self.assertEqual(body_from_text(text_article(a, c)), a.body)
        self.assertFalse(has_body(None, None))
        self.assertFalse(has_body("本期编辑 周某", {"editor": "周某"}))
        self.assertFalse(has_body("本期编辑 周某", {}))

    def test_keep_brief_reports_and_unlabelled_line(self):
        for text in ("晴", "停课。", "文", "42", "好！本期编辑 小刘", "本期编辑 小刘\n新",
                     "新华社\n停运\n编辑：小余", "文中提到[此处配图未能保存]。", "作者：夏夏\n停！",
                     "作者：未知 记者：天月 今日停课。",
                     "张某说，记者仍在现场。", "编辑部已更正。", "总理会见责任编辑 张某。"):
            with self.subTest(text=text):
                a = make(text)
                self.assertTrue(has_body(a.body, extract(a)))
        self.assertTrue(has_body("晴", {"raw": "晴", "author": "晴"}))

    def test_flattened_brief_after_heading(self):
        text = "记者 秋月  停课。"
        c = extract(make(text))
        self.assertEqual((c["reporter"], c["raw"]), ("秋月", "记者 秋月"))
        self.assertTrue(has_body(text, c))
        self.assertEqual(extract(make("记者 秋月  青云"))["reporter"], "秋月  青云")
        collapsed = "记者 秋月 今日停课。\n本期编辑 小夏"
        c = extract(make(collapsed))
        self.assertFalse(c["reporter"])
        self.assertTrue(has_body(collapsed, c))

    def test_references_to_staff_in_running_text(self):
        for text in ("会议要求责任编辑 严格把关", "参与采访的责任编辑 张三参加了活动",
                     "这位责任编辑 许某", "本期编辑 周一曾主持研讨会", "本期编辑 负责统筹"):
            with self.subTest(text=text):
                c = extract(make(text))
                self.assertFalse(credited_editor(c))
                self.assertTrue(has_body(text, c))
        self.assertEqual(credited_editor(extract(make("报道结束。责任编辑 张三"))), "张三")


class TextTests(TestCase):
    def test_exact_roundtrip_unicode_and_punctuation(self):
        a = make("  第一行\n\n第二行。\r\n🌍\n责任编辑：星星\n\n", header="小鱼")
        data = text_article(a)
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(body_from_text(data), a.body)
        self.assertIn("小鱼", data.decode("utf-8-sig"))
        self.assertEqual(text_article(a, extract(a)), data)

    def test_user_text_may_contain_delimiter(self):
        a = make("原样\r\n\r\n—— 正文 ——\r\n保留\n最后一行。")
        a.title = "测试\r\n\r\n—— 正文 ——\r\n自带标记"
        self.assertEqual(body_from_text(text_article(a)), a.body)

    def test_images_do_not_become_text(self):
        a = make()
        a.parts = [Part("image", "https://example.invalid/missing.jpg", "未知")]
        data = text_article(a)
        self.assertEqual(body_from_text(data), "")
        self.assertNotIn("missing.jpg", data.decode("utf-8-sig"))
        self.assertIn("未取得文字正文", data.decode("utf-8-sig"))

    def test_unknown_format_or_modified_file(self):
        data = text_article(make("测试文本"))
        for malformed in (b"", b"\xff\xd8", "测试文章\n这不是拾页导出".encode("utf8"), data[:-1], data+b"0"):
            self.assertEqual(body_from_text(malformed), "")


if __name__ == "__main__":
    main(verbosity=2)
