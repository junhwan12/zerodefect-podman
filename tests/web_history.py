from pathlib import Path
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from urllib.parse import urlsplit, parse_qs
from playwright.sync_api import sync_playwright, expect

web = Path("serving/web").resolve()

server = ThreadingHTTPServer(
    ("127.0.0.1", 0),
    partial(SimpleHTTPRequestHandler, directory=str(web))
)

Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"

held = []
requests = []
errors = []


def history_response(lot):
    return {
        "records": [{
            "filename": f"{lot}.png",
            "worker_account": "test-worker",
            "prediction": "normal",
            "created_at": "2026-12-15T00:00:00Z"
        }],
        "total": 1,
        "total_pages": 1
    }


def route_request(route):
    req = route.request
    url = urlsplit(req.url)

    if not req.url.startswith(base + "/"):
        return route.abort()

    if url.path == "/api/auth/me":
        return route.fulfill(json={
            "id": 1,
            "account_name": "test-worker",
            "role": "worker",
            "platform_admin": False
        })

    if url.path == "/api/inference/history":
        lot = parse_qs(url.query).get("lot_id", [""])[0]
        requests.append(lot)

        if lot == "lot-1":
            held.append(route)
            return

        return route.fulfill(json=history_response(lot))

    if url.path.startswith("/api/"):
        return route.abort()

    if req.resource_type == "script":
        if Path(url.path).name != "session.js":
            return route.abort()

    route.continue_()


def select_lot(page, lot):
    page.evaluate("""
        lot => window.dispatchEvent(new CustomEvent(
            'lot-history-filter',
            {detail: {lotId: lot}}
        ))
    """, lot)


try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 1080})

        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", route_request)

        page.route(
            "**/assets/zerodefect-ui/api-client.js",
            lambda route: route.continue_()
        )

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

        expect(page.locator("#inspection-screen")).to_be_visible()
        assert not errors, errors


        page.evaluate("""
            () => {
                window.__oldHistoryDelivered = false;
                window.__oldHistoryParsed = false;

                const original = window.fetch;

                window.fetch = async function (...args) {
                    const response = await original.apply(this, args);

                    if (response.url.includes('lot_id=lot-1')) {
                        const parse = response.json.bind(response);

                        response.json = (...args) => {
                            window.__oldHistoryParsed = true;
                            return parse(...args);
                        };

                        setTimeout(() => {
                            window.__oldHistoryDelivered = true;
                        }, 0);
                    }

                    return response;
                };
            }
        """)

        with page.expect_request(
            "**/api/inference/history?*"
        ):
            select_lot(page, "lot-1")

        select_lot(page, "lot-2")

        expect(page.locator("#history-lot-label")).to_have_text(
            "Lot 필터: lot-2"
        )

        expect(page.get_by_role(
            "button", name="lot-2.png 상세 보기"
        )).to_be_visible(timeout=3000)

        assert requests == ["lot-1", "lot-2"], requests
        assert not errors, errors

        print("PASS: Latest history filter requested")

        assert len(held) == 1
        held[0].fulfill(json=history_response("lot-1"))

        page.wait_for_function(
            "() => window.__oldHistoryDelivered === true"
        )

        assert not page.evaluate(
            "window.__oldHistoryParsed"
        )

        print("PASS: Stale response discarded before JSON parsing")

        expect(page.get_by_role(
            "button", name="lot-2.png 상세 보기"
        )).to_be_visible()

        expect(page.get_by_role(
            "button", name="lot-1.png 상세 보기"
        )).to_have_count(0)

        expect(page.locator("#history-lot-label")).to_have_text(
            "Lot 필터: lot-2"
        )

        assert not errors, errors

        print("PASS: Stale history response isolation")

        queries = []

        def search_route(route):
            params = parse_qs(urlsplit(route.request.url).query)
            queries.append(params)

            page_number = int(params.get("page", ["1"])[0])
            filename = params.get("filename", ["all"])[0]

            result = history_response(
                f"{filename}-{page_number}"
            )
            result["total"] = 2
            result["total_pages"] = 2

            route.fulfill(json=result)

        page.route(
            "**/api/inference/history?*",
            search_route
        )

        page.locator("#history-lot-clear").click()

        expect(page.get_by_role(
            "button", name="all-1.png 상세 보기"
        )).to_be_visible()

        assert "lot_id" not in queries[-1]
        print("PASS: Clear Lot filter")

        page.locator(
            '#history-search input[name="filename"]'
        ).fill("sample")

        page.locator("#load-history").click()

        expect(page.get_by_role(
            "button", name="sample-1.png 상세 보기"
        )).to_be_visible()

        assert queries[-1]["filename"] == ["sample"]
        print("PASS: Filename search")

        page.get_by_role(
            "button", name="다음 페이지", exact=True
        ).click()

        expect(page.get_by_role(
            "button", name="sample-2.png 상세 보기"
        )).to_be_visible()

        assert queries[-1]["page"] == ["2"]
        assert queries[-1]["filename"] == ["sample"]

        print("PASS: Pagination preserves search filters")
        assert not errors, errors




        # Concurrent authentication expiration events.
        page.route(
            "**/api/auth/me",
            lambda route: route.fulfill(
                status=401,
                json={"detail": "Session expired"}
            )
        )

        counts = page.evaluate("""
            async () => {
                let requests = 0;
                let resets = 0;
                const original = window.fetch;

                window.fetch = function (...args) {
                    if (args[0] === '/api/auth/me') {
                        requests++;
                    }
                    return original.apply(this, args);
                };

                window.addEventListener(
                    'console-session-reset',
                    () => resets++
                );

                for (let i = 0; i < 2; i++) {
                    window.dispatchEvent(
                        new Event('inspection-session-expired')
                    );
                }

                await Promise.resolve();
                return {requests, resets};
            }
        """)

        print("Concurrent session refresh:", counts)

        expect(page.locator("#login-form")).to_be_visible()
        expect(page.locator("#inspection-screen")).to_be_hidden()

        page.unroute_all(behavior="wait")

        assert counts == {
            "requests": 1,
            "resets": 1
        }, counts

        expect(page.get_by_role(
            "button", name="sample-2.png 상세 보기"
        )).to_have_count(0)

        assert not errors, errors

        print("PASS: Single-flight session refresh")
        print("PASS: Expired session history isolation")

        browser.close()
finally:
    server.shutdown()
    server.server_close()

print("HISTORY TEST PASSED")
