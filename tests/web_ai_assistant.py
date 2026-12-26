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

    if req.resource_type == "script":
        if Path(path).name not in (
            "api-client.js", "ai-assistant.js"
        ):
            return route.abort()

    route.continue_()


try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()

        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", route_request)

        page.add_init_script("""
            window.__mode = 'success';
            window.__calls = [];
            window.__expired = 0;

            window.addEventListener(
                'inspection-session-expired',
                () => window.__expired++
            );

            const nativeTimeout =
                AbortSignal.timeout.bind(AbortSignal);

            AbortSignal.timeout = ms => nativeTimeout(
                ms === 105000 && window.__mode === 'timeout'
                    ? 50 : ms
            );

            window.fetch = async (url, options) => {
                window.__calls.push({
                    url,
                    method: options.method,
                    body: JSON.parse(options.body)
                });

                window.__signal = options.signal;

                if (['pending', 'timeout'].includes(window.__mode)) {
                    return new Promise((resolve, reject) => {
                        const signal = options.signal;

                        if (signal.aborted) {
                            reject(signal.reason);
                            return;
                        }

                        signal.addEventListener(
                            'abort',
                            () => reject(signal.reason),
                            {once: true}
                        );
                    });
                }

                const expired = window.__mode === 'expired';

                return new Response(
                    JSON.stringify(expired
                        ? {detail: 'Session expired'}
                        : {
                            answer: 'Synthetic answer',
                            model: 'test-model',
                            notice: 'test'
                        }
                    ),
                    {status: expired ? 401 : 200}
                );
            };
        """)

        page.goto(base + "/zerodefect-ui.html")

        def login():
            page.evaluate("""
                window.dispatchEvent(new CustomEvent(
                    'session-ready',
                    {detail: {id: 1, role: 'worker'}}
                ))
            """)

        def submit(mode):
            page.evaluate("""
                mode => {
                    window.__mode = mode;
                    document.getElementById(
                        'ai-question'
                    ).value = 'test question';

                    document.getElementById(
                        'ai-chat-form'
                    ).dispatchEvent(new Event(
                        'submit', {
                            bubbles: true,
                            cancelable: true
                        }
                    ));
                }
            """, mode)

        login()
        submit("success")

        expect(page.locator("#ai-messages")).to_contain_text(
            "Synthetic answer"
        )
        expect(page.locator("#ai-send")).to_be_enabled()

        calls = page.evaluate("window.__calls")

        assert calls[0]["url"] == "/api/assistant/chat"
        assert calls[0]["method"] == "POST"
        assert calls[0]["body"]["question"] == "test question"

        print("PASS: Assistant response and request payload")

        submit("pending")

        expect(page.locator("#ai-send")).to_be_disabled()

        page.evaluate("""
            window.dispatchEvent(
                new Event('console-session-reset')
            )
        """)

        assert page.evaluate("window.__signal.aborted")

        expect(page.locator("#ai-messages article")).to_have_count(0)
        expect(page.locator("#ai-send")).to_be_enabled()

        print("PASS: Assistant request cancelled on session reset")

        login()
        submit("timeout")

        expect(page.locator("#ai-status")).to_contain_text(
            "응답 대기를 중단했습니다"
        )

        expect(page.locator("#ai-send")).to_be_enabled()

        print("PASS: Assistant timeout feedback")

        submit("expired")

        expect(page.locator("#ai-status")).to_contain_text(
            "Session expired"
        )

        assert page.evaluate("window.__expired") == 1
        assert page.evaluate("window.__calls.length") == 4
        assert not errors, errors

        print("PASS: Assistant session expiration")
        print("PASS: No automatic retry")

        browser.close()

finally:
    server.shutdown()
    server.server_close()

print("AI ASSISTANT TEST PASSED")
