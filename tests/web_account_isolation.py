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

session = {"id": 1}
errors = []
predictions = []


def route_request(route):
    req = route.request
    path = urlsplit(req.url).path

    if not req.url.startswith(base + "/"):
        return route.abort()

    if path == "/api/auth/me":
        account = session["id"]

        if account is None:
            return route.fulfill(status=401, json={})

        return route.fulfill(json={
            "id": account,
            "account_name": f"worker-{account}",
            "role": "worker",
            "platform_admin": False
        })

    if path == "/api/auth/login":
        email = req.post_data_json["email"]

        if email == "wrong@example.test":
            return route.fulfill(status=401, json={})

        session["id"] = {
            "worker1@example.test": 1,
            "worker2@example.test": 2
        }[email]

        return route.fulfill(json={})

    if path == "/api/auth/logout":
        session["id"] = None
        return route.fulfill(json={})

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


    if path == "/api/models/registry-d1-c1/prepare":
        return route.fulfill(json={"status": "ready"})

    if path == "/api/predict":
        predictions.append(req.method)

        if len(predictions) == 2:
            session["id"] = None
            return route.fulfill(status=401, json={
                "detail": "Session expired"
            })

        return route.fulfill(json={
            "is_anomaly": False,
            "prediction": "normal",
            "anomaly_score": 0.01,
            "threshold": 0.5,
            "review_required": False,
            "boxes": []
        })

    if path.startswith("/api/"):
        return route.abort()

    if req.resource_type == "script":
        if Path(path).name not in (
            "api-client.js", "session.js", "inspection-models.js", "inspection.js"
        ):
            return route.abort()

    route.continue_()


def expire(page):
    session["id"] = None

    page.evaluate("""
        window.dispatchEvent(
            new Event('inspection-session-expired')
        )
    """)

    expect(page.locator("#login-form")).to_be_visible()
    expect(page.locator("#inspection-screen")).to_be_hidden()


def login(page, account):
    page.locator("#login-email").fill(
        f"worker{account}@example.test"
    )

    page.locator("#login-password").fill(
        "synthetic-test-password"
    )

    page.locator(
        '#login-form button[type="submit"]'
    ).click()

    expect(page.locator("#account-name")).to_have_text(
        f"worker-{account}"
    )

    expect(page.locator("#inspection-screen")).to_be_visible()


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
            "worker-1"
        )

        expect(page.locator("#inspection-screen")).to_be_visible()

        image = page.evaluate("""
            async () => {
                const canvas = document.createElement('canvas');
                canvas.width = 184;
                canvas.height = 597;

                const ctx = canvas.getContext('2d');
                ctx.fillStyle = '#808080';
                ctx.fillRect(0, 0, 184, 597);

                const blob = await new Promise(
                    resolve => canvas.toBlob(resolve, 'image/png')
                );

                return Array.from(
                    new Uint8Array(await blob.arrayBuffer())
                );
            }
        """)

        page.locator("#files").set_input_files({
            "name": "account-1-test.png",
            "mimeType": "image/png",
            "buffer": bytes(image)
        })

        images = page.locator("#list .image-row")
        expect(images).to_have_count(1)

        page.evaluate("window.__originalPage = true")

        expire(page)

        page.evaluate("""
            window.__failedLoginExpirationEvents = 0;
            window.addEventListener(
                'inspection-session-expired',
                () => window.__failedLoginExpirationEvents++
            );
        """)

        page.locator("#login-email").fill("wrong@example.test")
        page.locator("#login-password").fill("wrong-password")
        page.locator('#login-form button[type="submit"]').click()

        expect(page.locator("#login-status")).to_contain_text(
            "이메일 또는 비밀번호가 올바르지 않습니다."
        )

        expect(
            page.locator('#login-form button[type="submit"]')
        ).to_be_enabled()

        assert page.evaluate(
            "window.__failedLoginExpirationEvents"
        ) == 0

        expect(page.locator("#inspection-screen")).to_be_hidden()

        print("PASS: Invalid login does not trigger session refresh")

        login(page, 1)

        expect(images).to_have_count(1)
        assert page.evaluate("window.__originalPage === true")

        print("PASS: Same-account data preservation")

        page.locator("#files").set_input_files({
            "name": "account-1-z-second.png",
            "mimeType": "image/png",
            "buffer": bytes(image)
        })

        expect(images).to_have_count(2)

        for role in ("detector", "classifier"):
            page.locator(f"#{role}-dropdown summary").click()

            option = page.locator(
                f"#{role}-options input[type=radio]"
            ).first

            expect(option).to_be_visible()
            option.check()

        page.evaluate("""
            () => {
                window.__predictCalls = [];
                const original = window.fetch;

                window.fetch = function(url, options) {
                    if (url === '/api/predict') {
                        window.__predictCalls.push({
                            file: options.body.get('file').name,
                            model: options.body.get('model_choice')
                        });
                    }

                    return original.call(this, url, options);
                };
            }
        """)

        page.locator("#inspect-button").click()

        expect(page.locator("#login-form")).to_be_visible()
        expect(page.locator("#inspection-screen")).to_be_hidden()

        assert predictions == ["POST", "POST"]

        print("PASS: Inspection interrupted by HTTP 401")

        login(page, 1)

        expect(images).to_have_count(2)

        normal = page.locator(
            '#list .thumb[data-result="normal"]'
        )

        expect(normal).to_have_count(1)

        resume = page.locator("#inspect-button")
        expect(resume).to_have_text("검사 재개")
        expect(resume).to_be_enabled()

        print("PASS: Completed result and batch preserved")

        resume.click()

        expect(normal).to_have_count(2)
        expect(page.locator("#inspection-action")).to_be_hidden()

        assert predictions == ["POST", "POST", "POST"]

        calls = page.evaluate("window.__predictCalls")

        assert [call["file"] for call in calls] == [
            "account-1-test.png",
            "account-1-z-second.png",
            "account-1-z-second.png"
        ], calls

        assert all(
            call["model"] == "registry-d1-c1"
            for call in calls
        ), calls

        print("PASS: Inspection batch resumed")
        print("PASS: Completed image not inspected again")
        print("PASS: Model selection preserved")

        assert not errors, errors


        expire(page)
        login(page, 2)

        expect(images).to_have_count(0)

        assert page.evaluate(
            "typeof window.__originalPage === 'undefined'"
        )

        print("PASS: Cross-account data isolation")
        print("PASS: Fresh page context after account switch")

        # Test session expiration while prediction is pending.
        page.locator("#files").set_input_files([
            {
                "name": name,
                "mimeType": "image/png",
                "buffer": bytes(image)
            }
            for name in ("delayed-a.png", "delayed-b.png")
        ])

        expect(images).to_have_count(2)

        for role in ("detector", "classifier"):
            page.locator(f"#{role}-dropdown summary").click()
            page.locator(
                f"#{role}-options input[type=radio]"
            ).first.check()

        delayed_requests = []
        held_routes = []

        result = {
            "is_anomaly": False,
            "prediction": "normal",
            "anomaly_score": 0.01,
            "threshold": 0.5,
            "review_required": False,
            "boxes": []
        }

        def delayed_prediction(route):
            delayed_requests.append(route.request.method)

            if len(delayed_requests) == 1:
                held_routes.append(route)
            else:
                route.fulfill(json=result)

        page.route("**/api/predict", delayed_prediction)

        with page.expect_request("**/api/predict"):
            page.locator("#inspect-button").click()

        expire(page)

        assert len(held_routes) == 1
        assert len(delayed_requests) == 1

        print("PASS: Session expired during pending prediction")

        held_routes.pop().fulfill(json=result)

        expect(page.locator("#inspect-button")).not_to_have_text(
            "검사 실행 중"
        )

        print(
            "Prediction requests after expiration:",
            len(delayed_requests)
        )

        assert len(delayed_requests) == 1, delayed_requests

        print("PASS: No additional prediction after session reset")

        login(page, 2)

        normal = page.locator(
            '#list .thumb[data-result="normal"]'
        )

        expect(images).to_have_count(2)
        expect(normal).to_have_count(1)

        resume = page.locator("#inspect-button")

        expect(resume).to_have_text("검사 재개")
        expect(resume).to_be_enabled()

        assert len(delayed_requests) == 1

        print("PASS: Pending prediction result preserved")

        resume.click()

        expect(normal).to_have_count(2)
        expect(page.locator("#inspection-action")).to_be_hidden()

        assert len(delayed_requests) == 2, delayed_requests

        print("PASS: Remaining inspection resumed after login")
        print("PASS: Delayed prediction did not cause duplicate request")

        # Test stale HTTP 401 after same-account re-login.
        page.unroute("**/api/predict", delayed_prediction)

        page.reload()

        expect(page.locator("#inspection-screen")).to_be_visible()
        expect(images).to_have_count(0)

        page.locator("#files").set_input_files([
            {
                "name": name,
                "mimeType": "image/png",
                "buffer": bytes(image)
            }
            for name in ("stale-a.png", "stale-b.png")
        ])

        expect(images).to_have_count(2)

        for role in ("detector", "classifier"):
            page.locator(f"#{role}-dropdown summary").click()
            page.locator(
                f"#{role}-options input[type=radio]"
            ).first.check()

        stale_requests = []
        stale_routes = []

        def stale_prediction(route):
            stale_requests.append(route.request.method)

            if len(stale_requests) == 1:
                stale_routes.append(route)
            else:
                route.fulfill(json=result)

        page.route("**/api/predict", stale_prediction)

        with page.expect_request("**/api/predict"):
            page.locator("#inspect-button").click()

        expire(page)

        assert len(stale_routes) == 1

        login(page, 2)

        expect(page.locator("#inspection-screen")).to_be_visible()

        page.evaluate("""
            window.__stalePredictionEvents = 0;

            window.addEventListener(
                'inspection-session-expired',
                () => window.__stalePredictionEvents++
            );
        """)

        stale_routes.pop().fulfill(
            status=401,
            json={"detail": "Previous session expired"}
        )

        resume = page.locator("#inspect-button")

        expect(resume).to_have_text("검사 재개")
        expect(resume).to_be_enabled()

        assert page.evaluate(
            "window.__stalePredictionEvents"
        ) == 0

        assert len(stale_requests) == 1

        print("PASS: Stale prediction HTTP 401 ignored")
        print("PASS: No unnecessary session refresh")

        resume.click()

        expect(normal).to_have_count(2)
        expect(page.locator("#inspection-action")).to_be_hidden()

        assert len(stale_requests) == 3

        print("PASS: Failed prediction resumed after re-login")



        assert not errors, errors


        assert not errors, errors

        page.evaluate("window.__logoutPage = true")

        page.locator("#logout-button").click()

        expect(page.locator("#login-form")).to_be_visible()
        expect(page.locator("#inspection-screen")).to_be_hidden()
        expect(images).to_have_count(0)

        assert page.evaluate(
            "typeof window.__logoutPage === 'undefined'"
        )

        print("PASS: Logout clears inspection page context")

        assert not errors, errors

        page.unroute_all(behavior="wait")
        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("ACCOUNT ISOLATION TEST PASSED")
