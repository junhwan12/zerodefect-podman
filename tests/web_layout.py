"""Static layout matrix and real shell-control interaction; no external services."""
import itertools
import os
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

web = Path('serving/web').resolve()
markup = (web / 'zerodefect-ui.html').read_text(encoding='utf-8')
# Isolate the rendered styles from API calls; existing functional tests cover APIs.
markup = re.sub(r'<script\b[^>]*>.*?</script>', '', markup, flags=re.S)
markup = re.sub(r'<link rel="stylesheet" href="([^"]+)">',
                lambda m: '<style>' + (web / m[1]).read_text(encoding='utf-8') + '</style>', markup)
PANELS = ('inspect', 'history', 'monitor', 'training', 'lots', 'lines', 'invite', 'workspaces')
WIDTHS = (320, 390, 600, 768, 900, 901, 1024, 1280, 1440, 1600, 1601, 1920)

with sync_playwright() as p:
    options = {'executable_path': os.environ['CHROMIUM_EXECUTABLE']} if os.environ.get('CHROMIUM_EXECUTABLE') else {}
    browser = p.chromium.launch(**options)
    page = browser.new_page(viewport={'width': 1440, 'height': 1080}, color_scheme='light')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/*', lambda route: route.abort())
    page.set_content(markup)
    page.evaluate("document.querySelector('main').style.removeProperty('display')")
    total = 0
    for w in WIDTHS:
        page.set_viewport_size({'width': w, 'height': 1080})
        for theme, scale, sidebar, aux, panel in itertools.product(
            ('light', 'dark'), (1, 1.5), (False, True), (False, True), PANELS
        ):
            result = page.evaluate('''({theme,scale,sidebar,aux,panel})=>{
                const root = document.documentElement;
                root.dataset.theme = theme;
                root.style.setProperty('--text-scale',scale);
                const main = document.querySelector('main');
                main.classList.toggle('sidebar-collapsed',sidebar);
                main.classList.toggle('aux-collapsed',aux);
                for (const el of document.querySelectorAll('.console-workspace > [id^="panel-"]'))
                    el.hidden = el.id !== 'panel-' + panel;
                document.getElementById('worker-monitor-dashboard').hidden = false;
                document.getElementById('invite-form').hidden = false;
                return {width:root.clientWidth,scroll:root.scrollWidth};
            }''', dict(theme=theme, scale=scale, sidebar=sidebar, aux=aux, panel=panel))
            assert result['scroll'] <= result['width'] + 1, (w, theme, scale, sidebar, aux, panel, result)
            total += 1
    print(f'PASS: {total} static layout cases without horizontal document overflow')
    # Contrast of semantic text and control tokens in both themes.
    pairs = [('ink','surface'),('muted','surface'),('muted','bg'),('muted','surface-subtle'),
             ('on-primary','primary'),('blue-ink','blue-soft'),('normal-ink','normal-bg'),
             ('defect-ink','defect-bg'),('untyped-ink','untyped-bg'),('error-ink','error-bg'),
             ('input-line','surface'),('focus','surface')]
    for theme in ('light', 'dark'):
        ratios = page.evaluate('''({theme,pairs})=>{
            document.documentElement.dataset.theme=theme;
            const css=getComputedStyle(document.documentElement);
            function lum(name){
                const hex=css.getPropertyValue('--'+name).trim();
                const rgb=hex.slice(1).match(/../g).map(v=>parseInt(v,16)/255);
                return rgb.map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4)
                    .reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
            }
            return pairs.map(([a,b])=>{const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);});
        }''',dict(theme=theme,pairs=pairs))
        for pair, ratio in zip(pairs, ratios):
            minimum = 3 if pair[0] in ('input-line','focus') else 4.5
            assert ratio >= minimum, (theme,pair,ratio)
    print('PASS: 24 semantic contrast pairs (not a full accessibility audit)')
    # Load the actual shell controller and exercise its controls without API requests.
    page.set_viewport_size({'width':390,'height':844})
    page.set_content(markup)
    page.evaluate("document.querySelector('main').style.removeProperty('display')")
    page.add_script_tag(content=(web/'assets/zerodefect-ui/text-size.js').read_text(encoding='utf-8'))
    sidebar = page.locator('#console-sidebar')
    aux = page.locator('#console-aux-panel')
    assert not sidebar.is_visible()
    assert not aux.is_visible()
    page.locator('#toggle-sidebar').click()
    assert sidebar.is_visible()
    page.keyboard.press('Escape')
    assert not sidebar.is_visible()
    assert page.locator('#toggle-sidebar').get_attribute('aria-expanded') == 'false'
    page.locator('#toggle-aux-panel').click()
    assert aux.is_visible()
    page.locator('#close-aux-panel').click()
    assert not aux.is_visible()
    page.locator('#theme-toggle').click()
    assert page.locator('html').get_attribute('data-theme') == 'dark'
    for _ in range(5):
        page.locator('#text-size-increase').click()
    assert page.locator('#text-size-reset').inner_text() == '150%'
    assert page.locator('#text-size-increase').is_disabled()
    page.locator('#text-size-reset').click()
    assert page.locator('#text-size-reset').inner_text() == '100%'
    assert not errors, errors
    print('PASS: Mobile panel controls, theme, text scaling and Escape')
    browser.close()
print('LAYOUT TEST PASSED')
