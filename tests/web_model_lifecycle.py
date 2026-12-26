from pathlib import Path
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect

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

    if path == "/api/health":
        return route.fulfill(json={
            "model_loaded": True,
            "classifier_loaded": True
        })

    if path == "/api/models/versions":
        return route.fulfill(json={
            "detectors": [{"version": 1, "status": "READY"}],
            "classifiers": [{"version": 1, "status": "READY"}]
        })

    if path.startswith("/api/"):
        return route.abort()

    if req.resource_type == "script":
        if Path(path).name not in ("api-client.js", "inspection-models.js", "inspection.js"):
            return route.abort()

    route.continue_()


try:
    with sync_playwright() as p:
        browser = p.chromium.launch()

        page = browser.new_page(
            viewport={"width": 1920, "height": 1080}
        )

        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", route_request)

        page.add_init_script("""
            window.__modelIntervals = new Set();

            const originalSet = window.setInterval;
            const originalClear = window.clearInterval;

            window.setInterval = function(fn, delay, ...args) {
                const id = originalSet.call(
                    window, fn, delay, ...args
                );

                if (delay === 10000) {
                    window.__modelIntervals.add(id);
                }

                return id;
            };

            window.clearInterval = function(id) {
                window.__modelIntervals.delete(id);
                return originalClear.call(window, id);
            };
        """)

        page.goto(base + "/zerodefect-ui.html")

        page.evaluate("""
            () => {
                document.getElementById(
                    'inspection-screen'
                ).style.removeProperty('display');

                window.dispatchEvent(new CustomEvent(
                    'session-ready',
                    {detail: {id: 1, role: 'worker'}}
                ));
            }
        """)

        expect(
            page.locator("#detector-options input")
        ).to_have_count(1)


        page.evaluate("""
            () => {
                const original = window.fetch;

                window.fetch = function(url, options) {
                    if (url === '/api/models/versions') {
                        window.__modelRequestSignal = options.signal;
                        window.fetch = original;

                        return new Promise((resolve, reject) => {
                            options.signal.addEventListener(
                                'abort',
                                () => reject(new DOMException(
                                    'Aborted', 'AbortError'
                                )),
                                {once: true}
                            );
                        });
                    }

                    return original.call(this, url, options);
                };
            }
        """)

        page.evaluate("""
            document.getElementById('detector-dropdown').open = true
        """)

        page.wait_for_function(
            "() => window.__modelIntervals.size === 1"
        )

        print("PASS: Model polling started")

        page.evaluate("""
            window.dispatchEvent(
                new Event('console-session-reset')
            )
        """)


        remaining = page.evaluate(
            "() => window.__modelIntervals.size"
        )

        print("Remaining model polling timers:", remaining)

        assert remaining == 0, remaining

        assert not page.locator(
            "#detector-dropdown"
        ).evaluate("el => el.open")

        assert not errors, errors

        print("PASS: Model polling cleared on session reset")

        assert page.evaluate(
            "() => window.__modelRequestSignal.aborted"
        )

        print("PASS: Pending model request aborted")

        with page.expect_request("**/api/models/versions"):
            page.evaluate("""
                window.dispatchEvent(new CustomEvent(
                    'session-ready',
                    {detail: {id: 2, role: 'worker'}}
                ))
            """)

        expect(
            page.locator("#detector-options input")
        ).to_have_count(1)

        print("PASS: Model lookup restarted after login")

        page.evaluate("""
            document.getElementById('detector-dropdown').open = true
        """)

        page.wait_for_function(
            "() => window.__modelIntervals.size === 1"
        )

        page.evaluate("""
            document.getElementById('detector-dropdown').open = false
        """)

        page.wait_for_function(
            "() => window.__modelIntervals.size === 0"
        )

        print("PASS: Model polling restarted and stopped normally")

        assert not errors, errors

        page.unroute_all(behavior="wait")

        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("MODEL LIFECYCLE TEST PASSED")
