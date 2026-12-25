"""榜单页渲染验证：手机尺寸、真实数据、收集 JS 异常"""
import os
from DrissionPage import ChromiumPage, ChromiumOptions

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'out_rank')
URL = 'file:///' + os.path.join(OUT, 'index.html').replace('\\', '/')

co = (ChromiumOptions()
      .set_browser_path(CHROME)
      .set_local_port(9344)
      .headless(True)
      .set_argument('--hide-scrollbars')
      .set_argument('--allow-file-access-from-files')
      .set_argument('--proxy-server=http://127.0.0.1:7897'))
page = ChromiumPage(co)
page.run_cdp('Runtime.enable')

try:
    page.run_cdp('Emulation.setDeviceMetricsOverride', width=390, height=844,
                 deviceScaleFactor=2, mobile=True)
    page.get(URL)
    page.wait(3)

    info = page.run_js("""
        return {
          w: innerWidth, sw: document.documentElement.scrollWidth,
          tabs: Array.from(document.querySelectorAll('#nav button')).map(b=>b.textContent),
          statCards: document.querySelectorAll('.stat div').length,
          sub: document.getElementById('sub').textContent
        };
    """)
    print('视口 %d 滚动宽 %d 标签 %s' % (info['w'], info['sw'], '/'.join(info['tabs'])))
    print('概览卡片 %d 条 副标题: %s' % (info['statCards'], info['sub']))
    page.get_screenshot(path=os.path.join(OUT, 'ui_overview.png'), full_page=False)

    page.run_js("document.querySelector('[data-k=\"overall\"]').click()")
    page.wait(4)
    ov = page.run_js("""
        return { cards: document.querySelectorAll('.card').length,
                 sw: document.documentElement.scrollWidth,
                 codes: Array.from(document.querySelectorAll('.code')).slice(0,5).map(e=>e.textContent),
                 imgs: Array.from(document.querySelectorAll('.card img')).slice(0,5).map(i=>i.naturalWidth),
                 sub: document.getElementById('sub').textContent }
    """)
    print('\n[总榜] 卡片 %d 滚动宽 %d  %s' % (ov['cards'], ov['sw'], ov['sub']))
    print('  番号:', ov['codes'])
    print('  封面宽度:', ov['imgs'])
    page.get_screenshot(path=os.path.join(OUT, 'ui_overall.png'), full_page=False)

    page.run_js("document.querySelector('[data-k=\"genre\"]').click()")
    page.wait(2)
    gg = page.run_js("""
        return { groups: Array.from(document.querySelectorAll('.sect')).map(e=>e.textContent),
                 btns: document.querySelectorAll('main button').length }
    """)
    print('\n[题材] 分组:', gg['groups'], '按钮', gg['btns'])
    page.get_screenshot(path=os.path.join(OUT, 'ui_genre.png'), full_page=False)

    page.run_js("document.querySelectorAll('main button')[3].click()")
    page.wait(4)
    g1 = page.run_js("""
        return { cards: document.querySelectorAll('.card').length,
                 sub: document.getElementById('sub').textContent,
                 first: (document.querySelector('.code')||{}).textContent||'' }
    """)
    print('[题材-第4个] 卡片 %d %s 首个 %s' % (g1['cards'], g1['sub'], g1['first']))
    page.get_screenshot(path=os.path.join(OUT, 'ui_genre_list.png'), full_page=False)

    page.run_js("document.querySelector('[data-k=\"actress\"]').click()")
    page.wait(2)
    ac = page.run_js("""
        return { rows: document.querySelectorAll('.act').length,
                 first: Array.from(document.querySelectorAll('.act')).slice(0,3).map(e=>e.innerText.replace(/\\n/g,' | ')) }
    """)
    print('\n[女优榜] 行数 %d' % ac['rows'])
    print('  前三:', ac['first'])
    page.get_screenshot(path=os.path.join(OUT, 'ui_actress.png'), full_page=False)

    errs = page.run_js("return window.__errs || []")
    print('\nJS 异常:', errs)
finally:
    page.quit()
