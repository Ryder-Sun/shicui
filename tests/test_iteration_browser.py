import json
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]


def test_goal_submission_topic_citations_and_download(tmp_path):
    submitted, errors = [], []
    reports = [{'id': f'r{i}', 'title': f'报告{i}', 'group_id': 'g1', 'platform': 'douyin'} for i in range(1, 3)]
    summary = {
        'group_id': 'g1', 'title': '学习专题',
        'common_themes': [{'text': '<img src=x onerror=alert(1)>共同主题', 'source_ids': ['r1', 'r2'], 'kind': '模型综合'}],
        'consensus': [], 'differences': [],
        'actions': [{'text': '安排一次实践', 'source_ids': ['r1'], 'kind': '模型建议'}],
        'sources': [{'report_id': item['id'], 'title': item['title'], 'input_truncated': False} for item in reports],
        'limitations': ['现有资料未支持明确分歧。'], 'markdown': '# 学习专题\n[来源](/api/v1/reports/r1/view)\n',
    }

    def serve(route):
        request = route.request
        path = request.url.split('shicui.test', 1)[1].split('?', 1)[0]
        if path.startswith('/api/v1/'):
            if path == '/api/v1/jobs' and request.method == 'POST':
                submitted.append(request.post_data_json)
                body = {'jobs': [], 'rejected': []}
            elif path == '/api/v1/jobs':
                body = {'jobs': []}
            elif path == '/api/v1/reports':
                body = {'reports': reports, 'groups': [{'id': 'g1', 'name': '学习', 'report_count': 2}]}
            elif path == '/api/v1/auth/douyin/status':
                body = {'state': 'idle', 'logged_in': False}
            elif path == '/api/v1/report-groups/g1/summary':
                body = summary
            elif path.endswith('/view'):
                route.fulfill(content_type='text/html; charset=utf-8', body='<html lang="zh-CN">报告原文</html>')
                return
            else:
                body = {}
            route.fulfill(content_type='application/json', body=json.dumps(body))
        else:
            file = ROOT / 'web' / ('index.html' if path == '/' else path.removeprefix('/assets/'))
            content_type = {'.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.html': 'text/html'}.get(file.suffix, 'text/plain')
            route.fulfill(content_type=content_type, body=file.read_bytes())

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Exception:  # 本机没装 Playwright 自带 Chromium 时退回系统 Chrome
            browser = playwright.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(accept_downloads=True)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/*', serve)
        page.goto('http://shicui.test/')
        page.locator('#video-input').fill('https://www.douyin.com/video/123')
        page.locator('#goal-toggle').click()
        page.locator('#analysis-goal').fill('请整理新手步骤')
        page.locator('#import-submit').click()
        page.wait_for_function('document.getElementById("import-submit").disabled === false')
        assert submitted == [{'text': 'https://www.douyin.com/video/123', 'analysis_goal': '请整理新手步骤'}]
        page.goto('http://shicui.test/#library')
        page.locator('[data-filter-group="g1"]').click()
        page.locator('#generate-group-summary').click()
        page.locator('#topic-summary-heading').wait_for()
        assert page.locator('#topic-summary').is_visible()
        assert page.locator('#topic-summary img').count() == 0
        assert page.locator('#topic-summary').inner_text().count('资料不足') == 2
        with page.expect_download() as event:
            page.locator('#download-topic-summary').click()
        event.value.save_as(tmp_path / 'topic.md')
        assert (tmp_path / 'topic.md').read_text() == summary['markdown'].replace('](/api/', '](http://shicui.test/api/')
        page.locator('.topic-citations a').first.click()
        page.wait_for_function('window.location.hash === "#report/r1"')
        page.locator('#page-report').wait_for(state='visible')
        page.frame_locator('#report-frame').get_by_text('报告原文', exact=True).wait_for(timeout=5000)
        assert not errors
        browser.close()
