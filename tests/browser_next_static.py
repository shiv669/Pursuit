from __future__ import annotations
import json, os, subprocess, sys, time
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1] / 'frontend' / 'out'
shots = Path(os.environ.get('TEMP', '/tmp')) / 'pursuit-next-screens'
shots.mkdir(parents=True, exist_ok=True)
server = subprocess.Popen([sys.executable, '-m', 'http.server', '18766', '--bind', '127.0.0.1', '--directory', str(root)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(40):
        try:
            urlopen('http://127.0.0.1:18766/', timeout=1); break
        except Exception: time.sleep(.25)
    else: raise RuntimeError('static server did not start')
    errors=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        for width,height in [(360,800),(390,844),(768,1024),(1440,1000)]:
            page=browser.new_page(viewport={'width':width,'height':height}, device_scale_factor=1)
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            failed=[]
            page.on('requestfailed', lambda req: failed.append(req.url))
            page.goto('http://127.0.0.1:18766/', wait_until='networkidle')
            assert page.title()
            assert page.locator('a.entry-link').count()==2
            assert page.locator('body').evaluate('(e)=>getComputedStyle(e).fontFamily')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), f'root overflow {width}'
            page.screenshot(path=str(shots/f'landing-{width}.png'), full_page=True)
            for route,heading in [('coordinator.html','Coordinate an event'),('participant.html','Join an event'),('recorded-demo.html',None)]:
                page.goto(f'http://127.0.0.1:18766/{route}', wait_until='networkidle')
                assert page.locator('body').evaluate('(e)=>getComputedStyle(e).backgroundColor') != 'rgba(0, 0, 0, 0)'
                if heading: assert page.get_by_role('heading',name=heading).count()==1, f'{route} heading at {width}'
                if route!='recorded-demo.html':
                    assert page.locator('button').filter(has_text='Sign in').count()==1
                    assert page.locator('body').evaluate('(e)=>getComputedStyle(e).fontFamily')
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), f'{route} overflow {width}'
                page.screenshot(path=str(shots/f'{route.removesuffix(".html")}-{width}.png'), full_page=True)
            page.close()
        browser.close()
    if errors or failed: raise AssertionError(json.dumps({'page_errors':errors,'failed_requests':failed}))
    print(json.dumps({'result':'PASS','viewports':[360,390,768,1440],'routes':['/','/coordinator.html','/participant.html','/recorded-demo.html'],'screenshots':str(shots),'authenticated':False,'note':'Static sign-in entry states only; no Cognito/API credentials used.'},indent=2))
finally:
    server.terminate(); server.wait(timeout=5)


