from app.render import _evidence_segment, _points_html, _transcript_segments, render_report


def test_quote_resolves_actual_segment_instead_of_model_time():
    segments = _transcript_segments('[0:00] 开头\n[1:03] 实践，才能检验方法。')
    segment, status = _evidence_segment({'quote': '“实践 才能检验方法”', 'time': '0:00'}, segments)
    assert not status and segment['id'] == 'ts-63' and segment['sec'] == 63


def test_duplicate_quotes_require_unique_timestamp():
    segments = _transcript_segments('[0:00] 重复观点\n[1:03] 重复观点\n[63:00] 末尾')
    assert _evidence_segment({'quote': '重复观点'}, segments) == (None, '原文多处出现')
    assert _evidence_segment({'quote': '重复观点', 'time': '1:03'}, segments)[0]['sec'] == 63
    assert _evidence_segment({'quote': '重复观点', 'time': '0:59'}, segments)[0] is None
    repeated_time = _transcript_segments('[1:03] 重复观点\n[01:03] 重复观点')
    assert _evidence_segment({'quote': '重复观点', 'time': '1:03'}, repeated_time)[0] is None


def test_untimed_and_duplicate_time_segments_keep_unique_original_anchors():
    segments = _transcript_segments('没有时间的原文\n[1:03] 第一段\n[01:03] 第二段')
    assert [segment['id'] for segment in segments] == ['source-1', 'ts-63', 'source-3']
    knowledge = {'viewpoints': [{'claim': '观点', 'evidence_ids': ['e1', 'e2']}], 'evidence': [
        {'id': 'e1', 'quote': '没有时间的原文', 'time': '0:00'},
        {'id': 'e2', 'quote': '第二段', 'time': '1:03'},
    ]}
    page = _points_html(knowledge, [], segments)
    assert 'href="#source-1">回查原文</a>' in page
    assert 'href="#source-3">回查原文 · 01:03</a>' in page
    assert page.count('data-seek=') == 1 and 'data-seek="0"' not in page


def test_unmatched_and_comment_quotes_never_seek():
    segments = _transcript_segments('[0:00] 某条评论')
    knowledge = {'viewpoints': [{'claim': '观点', 'evidence_ids': ['e1', 'e2']}], 'evidence': [
        {'id': 'e1', 'quote': '原文没有的内容', 'time': '0:00'},
        {'id': 'e2', 'kind': 'comment', 'quote': '某条评论', 'time': '0:00'},
    ]}
    page = _points_html(knowledge, [], segments)
    assert 'data-seek' not in page and 'href=' not in page
    assert page.count('原文未定位') == 2


def test_goal_and_quote_are_escaped_in_offline_report(tmp_path):
    analysis = {'analysis_goal': '<img src=x onerror=alert(1)>', 'knowledge': {
        'viewpoints': [{'claim': '测试观点', 'evidence_ids': ['e1']}],
        'evidence': [{'id': 'e1', 'quote': '真实原文', 'time': '9:00'}],
    }}
    path = render_report({'title': '测试'}, analysis, '[0:13] 真实原文', [], None, tmp_path, {})
    page = path.read_text()
    assert '阅读目标：</strong>&lt;img' in page
    assert '<img src=x' not in page
    assert 'href="#ts-13">回查原文 · 0:13</a>' in page
    assert 'data-seek="13"' in page and 'data-seek="540"' not in page
