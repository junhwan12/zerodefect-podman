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

    if path.startswith("/api/"):
        return route.fulfill(json={
            "items": [],
            "next_after": None
        })

    if req.resource_type == "script":
        if Path(path).name not in (
            "api-client.js", "lot.js"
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

        result = page.evaluate("""
            async () => {
                let expired = 0;
                let releaseBody;
                let previousSignal;

                window.addEventListener(
                    'inspection-session-expired',
                    () => expired++
                );

                const original = window.fetch;

                window.fetch = async (url, options) => {
                    if (url === '/api/test-stale-session') {
                        previousSignal = options.signal;

                        const response = new Response(
                            '{}', {status: 401}
                        );

                        response.json = () => new Promise(
                            (resolve, reject) => {
                                releaseBody = () => reject(
                                    new DOMException(
                                        'Body read aborted',
                                        'AbortError'
                                    )
                                );
                            }
                        );

                        return response;
                    }

                    if (url === '/api/test-current-session') {
                        return new Response('{}', {
                            status: 401
                        });
                    }

                    return new Response(
                        JSON.stringify({
                            items: [],
                            next_after: null
                        }),
                        {status: 200}
                    );
                };

                const login = id => window.dispatchEvent(
                    new CustomEvent('session-ready', {
                        detail: {id, role: 'worker'}
                    })
                );

                login(1);

                const oldRequest = window.LotConsole
                    .api('/test-stale-session')
                    .catch(error => error.message);

                while (!releaseBody) {
                    await new Promise(
                        resolve => setTimeout(resolve, 10)
                    );
                }

                const previousResponse =
                    await window.ZeroDefectApi.request(
                        '/api/test-current-session'
                    );

                const rawEvents = expired;

                window.dispatchEvent(
                    new Event('console-session-reset')
                );

                login(2);

                const staleGenerationNotified =
                    window.ZeroDefectApi.notifySessionExpired(
                        previousResponse
                    );

                releaseBody();
                await oldRequest;

                const staleEvents = expired;

                await window.LotConsole
                    .api('/test-current-session')
                    .catch(() => {});

                return {
                    previousAborted: previousSignal.aborted,
                    rawEvents,
                    staleGenerationNotified,
                    staleEvents,
                    currentEvents: expired - staleEvents
                };
            }
        """)

        print("Session generation result:", result)

        page.unroute_all(behavior="wait")

        assert result["rawEvents"] == 0, result
        assert result["staleGenerationNotified"] is False, result
        assert result["previousAborted"], result

        print("PASS: No implicit authentication event")
        print("PASS: Previous generation rejected without abort")
        assert result["staleEvents"] == 0, result
        assert result["currentEvents"] == 1, result
        assert not errors, errors

        print("PASS: Stale HTTP 401 ignored")
        print("PASS: Current HTTP 401 handled")

        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("SESSION GENERATION TEST PASSED")
