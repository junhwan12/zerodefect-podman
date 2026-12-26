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
    "counts": {"completed": 24, "failed": 1, "review": 2},
    "jobs": [{"status": "COMPLETED", "filename": "test.png", "attempts": 1, "request_id": "result-1"}]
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

        page.route(
            "**/assets/zerodefect-ui/api-client.js",
            lambda route: route.continue_()
        )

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
        expect(page.locator("#folder-sources")).to_contain_text("완료 24 · 검토 이관 2 · 실패 1")
        page.evaluate("window.addEventListener('lot-history-filter', e => window.result = e.detail)")
        page.get_by_role("button", name="검사 결과 보기").click()
        assert page.evaluate("window.result") == {"lotId": "lot-1", "requestId": "result-1"}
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

        # Hold the previous Lot request in flight.
        held = []

        page.evaluate("""
            () => {
                window.__oldLotSettled = false;
                const original = Response.prototype.json;

                Response.prototype.json = async function (...args) {
                    const data = await original.apply(this, args);

                    if (this.url.includes('/api/lots/lot-1/folder-sources')) {
                        setTimeout(() => {
                            window.__oldLotSettled = true;
                        }, 0);
                    }

                    return data;
                };
            }
        """)

        page.route(
            "**/api/lots/lot-1/folder-sources",
            lambda route: held.append(route),
            times=1
        )

        page.route(
            "**/api/lots/lot-2/folder-sources",
            lambda route: route.fulfill(json={
                "worker_enabled": True,
                "items": [{
                    **source,
                    "id": "source-2",
                    "input_directory": "/folder-input/source-2"
                }]
            })
        )

        with page.expect_request(
            "**/api/lots/lot-1/folder-sources"
        ):
            page.locator("#folder-refresh").click()

        page.evaluate("""
            () => window.dispatchEvent(new CustomEvent(
                'lot-detail-selected', {
                    detail: {
                        id: 'lot-2',
                        line_id: 1,
                        can_manage: true,
                        state: 'OPEN',
                        shipment: 'PENDING'
                    }
                }
            ))
        """)

        # Lot B must load while Lot A is still pending.
        expect(page.get_by_text(
            "NFS 입력 루트 아래 폴더명: source-2",
            exact=True
        )).to_be_visible(timeout=3000)

        assert len(held) == 1

        held[0].fulfill(json={
            "worker_enabled": True,
            "items": [source]
        })

        print("PASS: New Lot loads while previous request is pending")

        page.wait_for_function(
            "() => window.__oldLotSettled === true"
        )

        expect(page.get_by_text(
            "NFS 입력 루트 아래 폴더명: source-2",
            exact=True
        )).to_be_visible()

        expect(page.get_by_text(
            "NFS 입력 루트 아래 폴더명: source-1",
            exact=True
        )).to_have_count(0)

        print("PASS: Stale response isolation")



        assert not errors, errors
        print("PASS: No JavaScript runtime errors")


        page.route(
            "**/api/lots?*",
            lambda route: route.fulfill(json={
                "items": [],
                "next_after": None
            })
        )

        page.evaluate("""
            () => window.dispatchEvent(new CustomEvent(
                'session-ready', {
                    detail: {id: 1, role: 'worker'}
                }
            ))
        """)

        expect(page.locator("#lots-feedback")).to_have_text(
            "Lot 목록 조회 완료"
        )

        counts = page.evaluate("""
            async () => {
                let requests = 0;
                const original = window.fetch;

                window.fetch = function (...args) {
                    if (String(args[0]).startsWith('/api/lots?')) {
                        requests++;
                    }
                    return original.apply(this, args);
                };

                try {
                    window.dispatchEvent(
                        new Event('lot-inspection-saved')
                    );

                    window.dispatchEvent(
                        new Event('console-session-reset')
                    );

                    window.dispatchEvent(new CustomEvent(
                        'session-ready', {
                            detail: {id: 2, role: 'worker'}
                        }
                    ));

                    await new Promise(r => setTimeout(r, 700));
                    const afterReset = requests;

                    window.dispatchEvent(
                        new Event('lot-inspection-saved')
                    );

                    await new Promise(r => setTimeout(r, 700));

                    return {
                        afterReset,
                        afterSave: requests
                    };
                } finally {
                    window.fetch = original;
                }
            }
        """)

        print("Lot refresh timer counts:", counts)

        assert counts == {
            "afterReset": 1,
            "afterSave": 2
        }, counts

        print("PASS: Session-scoped Lot refresh timer")
        assert not errors, errors

        browser.close()
finally:
    server.shutdown()
    server.server_close()

print("FOLDER INGESTION TEST PASSED")
