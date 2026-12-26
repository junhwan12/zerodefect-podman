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
jobs = []
mutations = []
state = {"conflict": True}


def route_request(route):
    req = route.request
    path = urlsplit(req.url).path

    if not req.url.startswith(base + "/"):
        return route.abort()

    if path == "/api/auth/me":
        return route.fulfill(json={
            "id": 1,
            "account_name": "test-admin",
            "role": "admin",
            "platform_admin": False
        })

    if path == "/api/training/jobs":
        if req.method == "GET":
            return route.fulfill(json=jobs)

        if req.method == "POST":
            mutations.append({
                "path": path,
                "body": req.post_data_json
            })

            if state["conflict"]:
                return route.fulfill(status=409, json={})

            job = {
                "job_id": "test-job-1",
                "model": "anomaly",
                "status": "running",
                "register_model": False
            }

            jobs[:] = [job]
            return route.fulfill(json=job)

    if path == "/api/training/jobs/test-job-1/log":
        return route.fulfill(json={"log": "Synthetic training log"})

    if path == "/api/training/jobs/test-job-1/stop":
        mutations.append({
            "path": path,
            "body": req.post_data_json
        })

        jobs[0]["status"] = "cancelled"

        return route.fulfill(json=jobs[0])

    if path.startswith("/api/"):
        return route.abort()

    if req.resource_type == "script":
        if Path(path).name not in (
            "api-client.js", "session.js"
        ):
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

        expect(page.locator("#account-name")).to_have_text(
            "test-admin"
        )

        page.locator('[data-tab="training"]').click()

        start = page.locator("#training-start")
        stop = page.locator("#training-stop")
        feedback = page.locator("#training-feedback")

        expect(start).to_be_enabled()
        expect(stop).to_be_disabled()

        print("PASS: Training job list loaded")

        start.click()

        expect(feedback).to_contain_text(
            "다른 학습이 실행 중이거나 작업 상태가 바뀌었습니다."
        )

        expect(start).to_be_enabled()
        assert len(mutations) == 1

        print("PASS: HTTP 409 message preserved without retry")

        state["conflict"] = False

        start.click()

        expect(stop).to_be_enabled()
        expect(start).to_be_disabled()

        expect(page.locator("#training-log")).to_have_text(
            "Synthetic training log"
        )

        assert mutations[1]["body"] == {
            "model": "anomaly",
            "register_model": False
        }

        print("PASS: Training start payload and status")
        print("PASS: Training log lookup")

        stop.click()

        expect(start).to_be_enabled()
        expect(stop).to_be_disabled()

        assert len(mutations) == 3
        assert mutations[2]["path"].endswith("/stop")

        print("PASS: Training stop without automatic retry")

        page.locator('[data-tab="inspect"]').click()

        page.evaluate("""
            () => {
                const original = window.fetch;

                window.fetch = function(url, options) {
                    if (url === '/api/training/jobs') {
                        window.__trainingSignal = options.signal;

                        return new Promise((resolve, reject) => {
                            options.signal.addEventListener(
                                'abort',
                                () => reject(options.signal.reason),
                                {once: true}
                            );
                        });
                    }

                    return original.call(this, url, options);
                };
            }
        """)

        page.locator('[data-tab="training"]').click()

        page.wait_for_function(
            "() => Boolean(window.__trainingSignal)"
        )

        page.locator('[data-tab="inspect"]').click()

        assert page.evaluate(
            "window.__trainingSignal.aborted"
        )

        print("PASS: Training request cancelled on tab change")

        assert not errors, errors

        page.unroute_all(behavior="wait")
        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("TRAINING TEST PASSED")
