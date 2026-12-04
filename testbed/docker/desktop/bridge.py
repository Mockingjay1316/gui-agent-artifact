"""Controller-only setup/getter entrypoint, executed through Docker exec."""
import json
import os
import subprocess
import sys
import time
from contextlib import redirect_stdout

from playwright.sync_api import sync_playwright


def browser_action(action, p):
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp('http://127.0.0.1:1337', timeout=30000)
        context = browser.contexts[0]
        if action == 'login':
            page = context.new_page()
            page.goto(p['url'].rstrip('/') + '/login', wait_until='load')
            page.get_by_label('Username').fill(p['username'])
            page.get_by_label('Password', exact=True).fill(p['password'])
            page.get_by_role('button', name='Log in', exact=True).click()
            page.wait_for_load_state('networkidle', timeout=15000)
            if '/login' in page.url:
                raise RuntimeError('Reddit login did not leave the login page')
            return {'url': page.url}
        if action == 'chrome_open_tabs':
            for index, url in enumerate(p['urls_to_open']):
                page = context.new_page()
                page.goto(url, wait_until='load', timeout=60000)
                page.bring_to_front()
                if index == 0:
                    context.pages[0].close()  # Upstream closes only the original default tab.
            return {'urls': [page.url for page in context.pages]}
        if action == 'open_tabs_info':
            return [{'title': page.title(), 'url': page.url} for c in browser.contexts for page in c.pages]
        if action == 'info_from_websites':
            values = []
            page = context.new_page()
            try:
                for target in p['program_html']:
                    page.goto(target['url'], wait_until='load', timeout=60000)
                    if target['locator'] != '':
                        raise ValueError('Only the imported empty Reddit locator is supported')
                    values.append(page.content())
            finally:
                page.close()
            return values
    raise ValueError(action)


def main(action, p):
    if action == 'launch':
        with open('/tmp/rtc-setup.log', 'ab') as log:
            process = subprocess.Popen(p['command'], stdout=log, stderr=log, start_new_session=True)
        if p['command'][0] == 'google-chrome':
            import urllib.request
            deadline = time.monotonic() + 30
            while True:
                try:
                    urllib.request.urlopen('http://127.0.0.1:1337/json/version', timeout=1).close()
                    break
                except OSError:
                    if time.monotonic() >= deadline or process.poll() is not None:
                        raise RuntimeError('Chrome did not start; see /tmp/rtc-setup.log')
                    time.sleep(.25)
        return {'pid': process.pid}
    if action in ('login', 'chrome_open_tabs', 'open_tabs_info', 'info_from_websites'):
        return browser_action(action, p)
    if action == 'activate_window':
        # The wrapper sets WM_CLASS to google-chrome; CFT's instance name differs.
        subprocess.run(['wmctrl', '-xa', 'google-chrome'], check=True)
        subprocess.run(['wmctrl', '-r', ':ACTIVE:', '-b', 'add,maximized_vert,maximized_horz'], check=True)
        return {'active': subprocess.check_output(['xdotool', 'getactivewindow', 'getwindowname'], text=True).strip()}
    if action == 'decouple':
        time.sleep(2)
        results = []
        for command in p['commands']:
            result = subprocess.run(command, capture_output=True, text=True, timeout=60)
            output = {'command': command, 'exit_code': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr}
            results.append(output)
            if result.returncode:
                raise RuntimeError(f'Decouple command failed: {output}')
        return {'executed': len(p['commands']), 'results': results}
    if action == 'screenshot':
        import pyautogui
        pyautogui.screenshot().save(p['path'])
        return {'path': p['path']}
    raise ValueError(f'Unsupported desktop action: {action}')


if __name__ == '__main__':
    # Xlib prints startup diagnostics to stdout; keep the JSON channel separate.
    with redirect_stdout(sys.stderr):
        result = main(sys.argv[1], json.loads(sys.argv[2]))
    print(json.dumps(result))
