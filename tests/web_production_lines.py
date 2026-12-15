from pathlib import Path
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

web = Path("serving/web").resolve()

server = ThreadingHTTPServer(
    ("127.0.0.1", 0),
    partial(SimpleHTTPRequestHandler, directory=str(web))
)

Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"

errors = []


def route_request(route):
    req = route.request
    path = urlsplit(req.url).path

    if not req.url.startswith(base + "/"):
        return route.abort()

    if req.resource_type == "script":
        if Path(path).name != "production-lines.js":
            return route.abort()

    route.continue_()


try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()

        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", route_request)

        page.add_init_script("""
            window.__lineRequests = [];

            window.LotConsole = {
                async api(path) {
                    window.__lineRequests.push(path);
                    return {items: [], next_after: null};
                }
            };
        """)

        page.goto(base + "/zerodefect-ui.html")

        counts = page.evaluate("""
            async () => {
                const login = id => window.dispatchEvent(
                    new CustomEvent('session-ready', {
                        detail: {id, role: 'worker'}
                    })
                );

                const save = () => window.dispatchEvent(
                    new Event('lot-inspection-saved')
                );

                const count = () =>
                    window.__lineRequests.filter(
                        path => path.startsWith(
                            '/production-lines?'
                        )
                    ).length;

                const wait = () => new Promise(
                    resolve => setTimeout(resolve, 800)
                );

                login(1);
                await wait();

                window.__lineRequests.length = 0;

                save();

                window.dispatchEvent(
                    new Event('console-session-reset')
                );

                login(2);
                await wait();

                const afterReset = count();

                save();
                save();
                await wait();

                return {
                    afterReset,
                    afterSave: count()
                };
            }
        """)

        print("Production line request counts:", counts)

        assert counts == {
            "afterReset": 1,
            "afterSave": 2
        }, counts

        assert not errors, errors

        print("PASS: Session-scoped production line refresh")
        print("PASS: Refresh debounce preserved")

        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("PRODUCTION LINE TEST PASSED")
