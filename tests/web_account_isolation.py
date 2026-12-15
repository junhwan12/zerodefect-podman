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

        session["id"] = {
            "worker1@example.test": 1,
            "worker2@example.test": 2
        }[email]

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

    if path.startswith("/api/"):
        return route.abort()

    if req.resource_type == "script":
        if Path(path).name not in (
            "session.js", "inspection.js"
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
        login(page, 1)

        expect(images).to_have_count(1)
        assert page.evaluate("window.__originalPage === true")

        print("PASS: Same-account data preservation")

        expire(page)
        login(page, 2)

        expect(images).to_have_count(0)

        assert page.evaluate(
            "typeof window.__originalPage === 'undefined'"
        )

        print("PASS: Cross-account data isolation")
        print("PASS: Fresh page context after account switch")

        assert not errors, errors

        page.unroute_all(behavior="wait")
        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("ACCOUNT ISOLATION TEST PASSED")
