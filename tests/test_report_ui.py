from html.parser import HTMLParser
import re

from app.render import _parse_mindmap, _svg_wrap, _time_sec, render_report


class ReportParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.anchors = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if 'id' in values:
            self.ids.append(values['id'])
        if tag == 'a' and values.get('href', '').startswith('#ts-'):
            self.anchors.append(values['href'][1:])


def sample_report(tmp_path, **overrides):
    data = {
        'meta': {'title': '长视频 <script>测试</script> __COVER__', 'platform': 'douyin', 'duration_sec': 11568, 'source_url': 'javascript:alert(1)'},
        'analysis': {
            'one_liner': '摘要 <script>不执行</script>',
            'conclusion': '作者最终落点：这条结论应当渲染在结构化摘要里',
            'structure': [{'range': '0:00-1:03:06', 'summary': '第一段完整内容'}, {'range': '1:03:06-3:12:48', 'summary': '后半段完整内容'}],
            'core_points': [{'title': '视频观点', 'detail': '观点原文'}],
            'mindmap_md': '# 长视频\n## 背景\n- 一个很长而且需要完整显示的观点节点不能随意截断原视频所表达的核心内容\n- 同层节点\n## 方法\n- 回到实践',
            'knowledge': {'limitations': ['应删除的边界'], 'viewpoints': [{'id': 'v1', 'title': '核心观点', 'claim': '具体内容', 'confidence': '高', 'conditions': ['应删除的条件'], 'evidence_ids': ['e1', 'e2']}], 'evidence': [{'id': 'e1', 'time': '1:03:06', 'quote': '真实原文', 'support_status': 'matched'}, {'id': 'e2', 'time': '1:08:20', 'quote': '开篇', 'support_status': 'matched'}]},
        },
        'transcript': '[0:00] 开篇\n[1:03:06] 真实原文 <img onerror=alert(1)>\n[63:06] 同一个时间戳',
        'comments': [], 'cover_path': None, 'run_dir': tmp_path, 'models': {},
    }
    data.update(overrides)
    return render_report(**data).read_text()


def test_report_preserves_full_chapters_and_removes_unnecessary_ui(tmp_path):
    page = sample_report(tmp_path)
    assert '第一段完整内容' in page and '后半段完整内容' in page
    assert '视频结构总览' not in page
    assert '章节大纲' in page and '核心观点' in page
    assert 'question-block' not in page and '核心问题' not in page
    assert '结构化摘要' in page
    assert '<h3>问题</h3>' not in page
    assert '作者最终落点' not in page
    assert '3:12:48' in page and '--bg:#F4F1E8' in page
    for removed in ('适用边界', '应删除的边界', '应删除的条件', 'claim-index', 'confidence', '报告内容选择', '复习卡片', 'linear-gradient', 'cdn.'):
        assert removed not in page
    assert '<span class="brand">视萃</span>' in page


def test_safe_offline_report_and_exact_original_text_anchors(tmp_path):
    page = sample_report(tmp_path)
    assert '<script>测试</script>' not in page
    assert '&lt;script&gt;测试&lt;/script&gt; __COVER__' in page
    assert '<img onerror=' not in page
    assert 'javascript:alert(1)' not in page
    # 时间轴同步阅读器：所有可播放锚点走 data-seek，由内联脚本统一 seek
    assert 'data-seek' in page and 'function seekTo' in page
    assert 'data-seek="3786"' in page and '原文 · 1:03:06' in page
    assert 'data-seek="0"' in page
    parser = ReportParser()
    parser.feed(page)
    assert len(parser.ids) == len(set(parser.ids))
    assert set(parser.anchors).issubset(set(parser.ids))
    assert not re.search(r'<(?:script|link)[^>]+(?:src|href)=', page)


def test_legacy_input_and_indented_mindmap_siblings(tmp_path):
    page = sample_report(tmp_path, analysis={'core_points': [{'title': '旧观点', 'detail': '旧详情'}], 'structure': [{'range': '0:00-1:00', 'summary': '旧章节'}]})
    assert '旧观点' in page and '旧章节' in page
    root = _parse_mindmap('# 根\n## 分支\n- 子项甲\n  - 孙项\n- 子项乙')
    children = root['children'][0]['children']
    assert [node['text'] for node in children] == ['子项甲', '子项乙']
    assert children[0]['children'][0]['text'] == '孙项'
    assert _time_sec('1:03:06') == _time_sec('63:06') == 3786


def test_mindmap_keeps_complete_node_text():
    text = "一个很长而且需要完整显示的观点节点不能随意截断原视频所表达的核心内容"
    assert "".join(_svg_wrap(text)) == text
    assert len(_svg_wrap(text)) > 2


def test_mindmap_removes_outline_numbers_without_changing_numeric_meaning():
    markdown = "# 根\n## 一、为什么卖不出去\n- 三个人的结果\n## 二、三个拿到结果的人\n- 3.14 的计算\n- 1. 明确步骤"
    root = _parse_mindmap(markdown)
    assert [node["text"] for node in root["children"]] == ["为什么卖不出去", "三个拿到结果的人"]
    assert root["children"][0]["children"][0]["text"] == "三个人的结果"
    assert [node["text"] for node in root["children"][1]["children"]] == ["3.14 的计算", "明确步骤"]
    assert "一、" in markdown  # The analysis source remains unchanged.
