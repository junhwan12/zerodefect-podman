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

try:
    with sync_playwright() as p:
        browser = p.chromium.launch()

        cases = [
            ("training-list", "/api/training/jobs", "GET"),
            ("training-start", "/api/training/jobs", "POST"),
            ("training-log", "/api/training/jobs/test-job/log", "GET"),
            ("history-workers", "/api/inference/history/workers", "GET"),
            ("history-records", "/api/inference/history", "GET"),
        ]

        for name, target, method in cases:
            state = {
                "authenticated": True,
                "auth_requests": 0,
                "rejected": 0
            }

            errors = []

            def route_request(route):
                req = route.request
                path = urlsplit(req.url).path

                if not req.url.startswith(base + "/"):
                    return route.abort()

                if path == "/api/auth/me":
                    state["auth_requests"] += 1

                    if not state["authenticated"]:
                        return route.fulfill(status=401, json={})

                    return route.fulfill(json={
                        "id": 1,
                        "account_name": "test-admin",
                        "role": "admin",
                        "platform_admin": False
                    })

                if path == target and req.method == method:
                    state["authenticated"] = False
                    state["rejected"] += 1

                    return route.fulfill(status=401, json={})

                if path == "/api/training/jobs":
                    jobs = []

                    if name == "training-log":
                        jobs.append({
                            "job_id": "test-job",
                            "model": "anomaly",
                            "status": "running",
                            "register_model": False
                        })

                    return route.fulfill(json=jobs)

                if path == "/api/inference/history/workers":
                    return route.fulfill(json={"workers": []})

                if path == "/api/inference/history":
                    return route.fulfill(json={
                        "records": [],
                        "total": 0,
                        "total_pages": 1
                    })

                if path.startswith("/api/"):
                    return route.abort()

                if req.resource_type == "script":
                    if Path(path).name not in (
                        "api-client.js", "session.js"
                    ):
                        return route.abort()

                route.continue_()

            page = browser.new_page(
                viewport={"width": 1920, "height": 1080}
            )

            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route_request)

            page.add_init_script("""
                window.__expirationEvents = 0;

                window.addEventListener(
                    'inspection-session-expired',
                    () => window.__expirationEvents++
                );
            """)

            page.route(
                "**/assets/zerodefect-ui/training.js",
                lambda route: route.continue_()
            )

            page.route(
                "**/assets/zerodefect-ui/workspaces.js",
                lambda route: route.continue_()
            )

            page.route(
                "**/assets/zerodefect-ui/history.js",
                lambda route: route.continue_()
            )

            page.goto(base + "/zerodefect-ui.html")

            expect(
                page.locator("#inspection-screen")
            ).to_be_visible()

            if name.startswith("training"):
                page.locator('[data-tab="training"]').click()

                if name == "training-start":
                    start = page.locator("#training-start")
                    expect(start).to_be_enabled()
                    start.click()

            else:
                page.locator('[data-tab="history"]').click()

                if name == "history-records":
                    page.locator("#history-search").evaluate("""
                        form => form.dispatchEvent(
                            new Event('submit', {
                                bubbles: true,
                                cancelable: true
                            })
                        )
                    """)

            expect(page.locator("#login-form")).to_be_visible()

            expect(
                page.locator("#inspection-screen")
            ).to_be_hidden()

            assert state["auth_requests"] == 2, state
            assert state["rejected"] == 1, state

            assert page.evaluate(
                "window.__expirationEvents"
            ) == 1

            assert not errors, errors

            print(f"PASS: {name} HTTP 401 session expiration")
            print(f"PASS: {name} no automatic retry")

            page.unroute_all(behavior="wait")
            page.close()

        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("AUTH POLICY TEST PASSED")
