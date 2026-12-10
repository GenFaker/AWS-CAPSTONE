"""Folder-first workspace journey against an isolated browser preview.

Run with BALLAN_TEST_URL pointing to a test server with a disposable data directory.
This test creates and permanently deletes only records identified by its unique name.
No live AI calls or credentials are used.
"""
import os
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import sync_playwright, expect

BASE = os.environ.get('BALLAN_TEST_URL', 'http://127.0.0.1:8771')
suffix = uuid4().hex[:8]
folder_name = f'Folder journey {suffix}'
assessment_name = f'Assessment journey {suffix}'
Path('work/browser-checks').mkdir(parents=True, exist_ok=True)

with sync_playwright() as engine:
    browser = engine.chromium.launch(channel='chrome', headless=True)
    page = browser.new_page(viewport={'width': 1500, 'height': 1000}, has_touch=True)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(BASE)
    expect(page.locator('#dashboard-view')).to_be_visible()
    expect(page.locator('#dashboard-view h1')).to_have_text('Plan your website on AWS')
    expect(page.locator('#theme-toggle')).not_to_be_visible()
    expect(page.locator('#reading-size')).not_to_be_visible()
    expect(page.locator('#website-plan-static')).to_be_visible()
    page.set_viewport_size({'width': 390, 'height': 844})
    page.get_by_text('Serverless web app', exact=True).tap()
    expect(page.locator('#website-plan-static')).not_to_be_visible()
    expect(page.locator('#website-plan-serverless')).to_be_visible()
    page.get_by_text('Handle requests with API Gateway and Lambda', exact=True).tap()
    expect(page.get_by_role('link', name='AWS API authorization guide')).to_be_visible()
    page.locator('input[value=serverless]').press('ArrowRight')
    expect(page.locator('#website-plan-server')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.set_viewport_size({'width': 1500, 'height': 1000})
    page.screenshot(path='work/browser-checks/home.png')
    expect(page.locator('[data-view=planning], #planning-view')).to_have_count(0)

    page.locator('.settings-trigger').click()
    expect(page.locator('#settings-dialog')).to_be_visible()
    expect(page.locator('#theme-toggle')).to_be_visible()
    expect(page.locator('#reading-size')).to_be_visible()
    expect(page.locator('#provider-select')).to_be_visible()
    page.screenshot(path='work/browser-checks/settings.png')
    page.locator('#theme-toggle').click()
    expect(page.locator('#settings-dialog')).to_be_visible()
    page.locator('#theme-toggle').click()
    page.locator('#reading-size').select_option('1.25')
    page.locator('[data-close=settings-dialog]').first.click()

    expect(page.get_by_role('navigation', name='Main navigation').get_by_role('button', name='Assessment')).to_be_visible()
    page.get_by_role('button', name='Assess your website').click()
    expect(page.locator('#library-view')).to_be_visible()
    expect(page.locator('#library-list')).not_to_be_visible()
    expect(page.get_by_role('heading', name='Assessment', exact=True)).to_be_visible()
    expect(page.locator('#library-view .create-trigger:visible')).to_have_count(0)

    page.locator('#new-folder').click()
    page.locator('#folder-name').fill(folder_name)
    page.locator('#folder-submit').click()
    expect(page.locator('#folder-dialog')).not_to_be_visible()
    headers = {'X-Advisory-Token': page.locator('meta[name=advisory-token]').get_attribute('content')}
    workspace = page.request.get(BASE + '/api/workspace', headers=headers).json()
    folder = next(f for f in workspace['folders'] if f['name'] == folder_name)
    folder_row = page.locator('#folder-list > li').filter(has_text=folder_name)
    expect(folder_row.get_by_role('button', name=f'Rename {folder_name}').locator('svg')).to_be_visible()
    expect(folder_row.get_by_role('button', name=f'Delete {folder_name}').locator('svg')).to_be_visible()
    page.set_viewport_size({'width': 320, 'height': 900})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    folder_row.get_by_role('button', name=f'Rename {folder_name}').tap()
    expect(page.locator('#folder-new-name')).to_have_value(folder_name)
    page.locator('#folder-manage-dialog [data-close=folder-manage-dialog]').first.click()
    page.set_viewport_size({'width': 1500, 'height': 1000})
    page.screenshot(path='work/browser-checks/folders.png')
    page.locator('nav [data-view=library]').click()
    expect(page.locator('#library-list')).not_to_be_visible()
    page.locator(f'[data-folder-id="{folder["id"]}"]').click()
    expect(page.locator('#folder-view')).to_be_visible()
    expect(page.locator('#library-view')).to_be_visible()
    folder_toggle = page.locator(f'[data-folder-id="{folder["id"]}"]')
    expect(folder_toggle).to_have_attribute('aria-expanded', 'true')
    folder_toggle.press('Enter')
    expect(page.locator('#folder-view')).not_to_be_visible()
    expect(folder_toggle).to_have_attribute('aria-expanded', 'false')
    folder_toggle.press('Enter')
    expect(page.locator('#folder-view')).to_be_visible()
    assert page.locator('#folder-view').evaluate("el => !!el.closest('#folder-list > li')")
    expect(page.locator('#folder-view')).to_contain_text(folder_name)
    page.locator('#folder-view .create-trigger').click()
    expect(page.locator('#create-folder')).to_have_value(folder['id'])
    page.locator('#create-title').fill(assessment_name)
    page.locator('input[name=assessment-mode][value=single]').check()
    page.locator('#scope-service').select_option('s3')
    page.locator('#create-submit').click()
    expect(page.locator('#assessment-editor')).to_be_visible()
    for answer in page.locator('#checklist input[value=yes]').all():
        answer.check()
    page.locator('#save-assessment').click()
    expect(page.locator('#save-state')).to_contain_text('All changes saved')
    expect(page.locator('#generate-report')).to_be_enabled()
    page.locator('#generate-report').click()
    expect(page.locator('#report-view')).to_be_visible()
    expect(page.locator('#report-security')).to_be_visible()
    expect(page.locator('.network-panel, #network-detail, #network-viewport')).to_have_count(0)
    expect(page.get_by_text('Workspace Navigation', exact=True)).to_have_count(0)
    expect(page.locator('#report-security .chart-panel:visible')).to_have_count(2)
    assert page.locator('#report-security').evaluate(
        "section => section.nextElementSibling.id === 'report-findings'"
    )
    expect(page.locator('#report-findings')).to_have_js_property('open', False)
    expect(page.locator('#report-content')).not_to_be_visible()
    expect(page.locator('#export-md')).to_be_enabled()
    expect(page.locator('#export-txt')).to_be_enabled()
    page.locator('#report-findings-link').click()
    expect(page.locator('#report-findings')).to_have_js_property('open', True)
    expect(page.locator('#report-content')).to_be_visible()
    expect(page.locator('#report-content')).to_contain_text(assessment_name)
    context = page.locator('#report-content .report-context')
    expect(context).to_have_js_property('open', False)
    expect(context.locator('.service-overview')).not_to_be_visible()
    expect(page.locator('.service-findings-title')).to_be_visible()
    expect(page.locator('.service-report .ai-note')).to_be_visible()
    context.locator(':scope > summary').press('Enter')
    expect(context.locator('.service-overview h2')).to_have_text('Amazon S3')
    expect(context.locator('.service-overview')).to_be_visible()
    context.locator(':scope > summary').press('Enter')
    limitations = page.locator('#report-content .limitations')
    assert limitations.locator('summary').evaluate('el => el.offsetWidth < el.parentElement.clientWidth')
    limitations.locator('summary').click()
    expect(limitations.locator('.risk-body')).to_be_visible()
    assert page.locator('#report-findings').evaluate("el => getComputedStyle(el).borderLeftWidth") == '0px'
    assert page.locator('#report-findings > summary').evaluate(
        'el => el.offsetWidth < el.parentElement.clientWidth'
    )
    assert page.locator('#report-content .service-report').first.evaluate(
        "el => getComputedStyle(el).borderTopWidth"
    ) == '0px'
    first_finding = page.locator('#report-content .risk-card').first
    first_finding.locator('summary').click()
    expect(first_finding.locator('.risk-body')).to_be_visible()
    expect(page.locator('#security-source-note')).to_contain_text(assessment_name)
    workspace = page.request.get(BASE + '/api/workspace', headers=headers).json()
    record = next(a for a in workspace['assessments'] if a['title'] == assessment_name)
    saved = page.request.get(BASE + '/api/assessments/' + record['id'], headers=headers).json()
    handle = saved['latest_report_id']
    assert handle
    # A later report must not replace the chart source when viewing older history.
    newer_answers = {question: ('no' if question not in ('storage_files',) else 'yes') for question in saved['answers']}
    update = page.request.put(BASE + '/api/assessments/' + record['id'], headers=headers,
        data={'title': saved['title'], 'answers': newer_answers, 'revision': saved['revision']})
    assert update.ok, update.text()
    newer = update.json()
    generated = page.request.post(BASE + '/api/evaluate', headers=headers,
        data={'assessment_id': newer['id'], 'revision': newer['revision'], 'title': newer['title'],
              'scope': newer['scope'], 'answers': newer['answers'], 'settings': {'provider': 'mock'}})
    assert generated.ok, generated.text()
    newer_handle = generated.json()['handle']
    page.locator('#edit-assessment').click()
    expect(page.locator('#advisory-history')).to_have_js_property('open', False)
    expect(page.locator('#report-history')).not_to_be_visible()
    page.locator('#advisory-history > summary').press('Enter')
    expect(page.locator('#report-history')).to_be_visible()
    page.locator(f'#report-history [data-report-id="{handle}"]').click()
    expect(page.locator('#report-view')).to_be_visible()
    expect(page.locator('#report-findings')).to_have_js_property('open', False)
    expect(page.locator('#dashboard-stats article').first.locator('strong')).to_have_text('0')
    page.locator('#report-findings-link').click()
    expect(page.locator('#report-content')).to_be_visible()
    page.locator('#report-findings > summary').click()
    expect(page.locator('#report-content')).not_to_be_visible()

    Path('work/browser-checks').mkdir(parents=True, exist_ok=True)
    for width in [1500, 800, 390, 320]:
        page.set_viewport_size({'width': width, 'height': 1000})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), f'Overflow at {width}'
        page.screenshot(path=f'work/browser-checks/folder-report-{width}.png', full_page=True)
    page.set_viewport_size({'width': 1500, 'height': 1000})
    page.locator('nav [data-view=library]').click()
    expect(page.locator('#library-list')).not_to_be_visible()
    page.locator(f'[data-folder-id="{folder["id"]}"]').click()
    open_record = page.locator(f'[data-open-assessment="{record["id"]}"]')
    expect(open_record).to_be_visible()
    expect(page.locator('#library-list > li').filter(has_text=assessment_name)).to_have_count(1)
    page.set_viewport_size({'width': 320, 'height': 900})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.set_viewport_size({'width': 1500, 'height': 1000})
    page.screenshot(path='work/browser-checks/folder-contents.png')
    open_record.click()
    expect(page.locator('#review-view')).to_be_visible()
    expect(page.locator('#library-view')).to_be_visible()
    expect(page.locator('#folder-view')).to_be_visible()
    expect(open_record).to_have_attribute('aria-expanded', 'true')
    assert page.locator('#review-view').evaluate("el => !!el.closest('#library-list > li')")
    expect(page.locator('#review-view [data-view=folder]')).to_have_count(0)
    open_record.press('Enter')
    expect(page.locator('#review-view')).not_to_be_visible()
    expect(open_record).to_have_attribute('aria-expanded', 'false')
    open_record.press('Enter')
    expect(page.locator('#review-view')).to_be_visible()
    page.locator('#refresh-library').click()
    expect(page.locator('#refresh-library')).to_be_enabled()
    expect(page.locator('#review-view')).to_be_visible()
    expect(open_record).to_have_attribute('aria-expanded', 'true')
    page.locator('#assessment-search').fill('no-matching-record')
    expect(page.locator('#review-view')).not_to_be_visible()
    page.locator('#assessment-search').fill('')
    expect(page.locator('#review-view')).to_be_visible()
    expect(page.locator('#advisory-history')).to_have_js_property('open', False)
    # Switching files replaces the one inline review without leaving Assessment.
    sibling_response = page.request.post(BASE + '/api/assessments', headers=headers,
        data={'title': 'Second file ' + suffix, 'folder_id': folder['id'], 'scope': saved['scope']})
    assert sibling_response.ok, sibling_response.text()
    sibling = sibling_response.json()
    page.locator('#refresh-library').click()
    sibling_row = page.locator(f'[data-open-assessment="{sibling["id"]}"]')
    sibling_row.click()
    expect(sibling_row).to_have_attribute('aria-expanded', 'true')
    expect(open_record).to_have_attribute('aria-expanded', 'false')
    expect(page.locator('#review-view')).to_have_count(1)
    expect(page.locator('#assessment-record')).to_contain_text('This record has no generated advisory')
    expect(page.locator('#library-view')).to_be_visible()
    open_record.click()
    expect(sibling_row).to_have_attribute('aria-expanded', 'false')
    expect(page.locator('#assessment-record')).to_contain_text('Advisory saved')
    page.locator('#begin-edit').click()
    expect(page.locator('#assessment-editor')).to_be_visible()
    page.locator('#finish-editing').click()
    expect(page.locator('#library-view')).to_be_visible()
    expect(open_record).to_have_attribute('aria-expanded', 'true')
    expect(page.locator('#review-view')).to_be_visible()
    page.locator('#begin-edit').click()
    page.locator('#editor-snapshots').click()
    expect(page.locator('#report-history')).to_be_visible()
    expect(page.locator(f'#report-history [data-report-id="{newer_handle}"]')).to_be_visible()
    page.locator('nav [data-view=library]').click()
    page.locator(f'[data-delete-folder="{folder["id"]}"]').click()
    expect(page.locator('#folder-manage-description')).to_contain_text('Permanently')
    assert page.locator('#folder-destination:visible').count() == 0
    page.locator('#folder-manage-submit').click()
    expect(page.locator('#folder-manage-dialog')).not_to_be_visible()
    expect(page.locator(f'[data-folder-id="{folder["id"]}"]')).to_have_count(0)
    assert page.request.get(BASE + '/api/assessments/' + record['id'], headers=headers).status == 404
    assert page.request.get(BASE + '/api/reports/' + handle, headers=headers).status == 404
    assert page.request.get(BASE + '/api/reports/' + newer_handle, headers=headers).status == 404
    page.reload()
    page.locator('nav [data-view=library]').click()
    assert folder_name not in page.locator('#folder-list').inner_text()
    assert not errors, errors
    browser.close()
    print('Folder workflow, collapsed history and findings, snapshot-specific charts, responsive layouts, and cascading folder deletion passed.')

