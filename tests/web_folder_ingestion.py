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

source = {
    "id": "source-1",
    "line_id": 1,
    "enabled": True,
    "input_directory": "/folder-input/source-1",
    "jobs": []
}

requests = []
errors = []

def route_request(route):
    request = route.request
    path = urlsplit(request.url).path

    if not request.url.startswith(base + "/"):
        return route.abort()

    if path == "/api/lots/lot-1/folder-sources":
        return route.fulfill(json={
            "worker_enabled": True,
            "items": [source]
        })

    if path == "/api/lots/lot-1/folder-sources/source-1":
        payload = request.post_data_json
        requests.append((request.method, payload))

        if request.method != "PATCH":
            return route.fulfill(status=405, json={})

        source["enabled"] = payload["enabled"]
        return route.fulfill(json=source)

    if path.startswith("/api/"):
        return route.abort()

    if request.resource_type == "script":
        if Path(path).name not in (
            "lot.js", "folder-ingestion.js"
        ):
            return route.abort()

    route.continue_()


try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()

        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", route_request)

        page.goto(base + "/zerodefect-ui.html")

        page.evaluate("""
            () => {
                document.getElementById(
                    'inspection-screen'
                ).style.removeProperty('display');

                document.getElementById(
                    'panel-inspect'
                ).hidden = true;

                document.getElementById(
                    'panel-lots'
                ).hidden = false;

                document.getElementById(
                    'lot-detail'
                ).hidden = false;

                window.dispatchEvent(new CustomEvent(
                    'lot-detail-selected', {
                        detail: {
                            id: 'lot-1',
                            line_id: 1,
                            can_manage: true,
                            state: 'OPEN',
                            shipment: 'PENDING'
                        }
                    }
                ));
            }
        """)

        stop = page.get_by_role(
            "button", name="수집 중지", exact=True
        )

        expect(stop).to_be_visible()
        stop.click()

        resume = page.get_by_role(
            "button", name="수집 재개", exact=True
        )

        expect(resume).to_be_visible()
        assert requests == [("PATCH", {"enabled": False})]
        print("PASS: Stop collection")

        resume.click()

        expect(stop).to_be_visible()
        assert requests == [
            ("PATCH", {"enabled": False}),
            ("PATCH", {"enabled": True})
        ]

        print("PASS: Resume collection")

        assert not errors, errors
        print("PASS: No JavaScript runtime errors")

        browser.close()
finally:
    server.shutdown()
    server.server_close()

print("FOLDER INGESTION TEST PASSED")
