from pathlib import Path
from playwright.sync_api import sync_playwright

client = Path(
    "serving/web/assets/zerodefect-ui/api-client.js"
).resolve()

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()

    page.add_script_tag(path=str(client))

    results = page.evaluate("""
        async () => {
            const api = window.ZeroDefectApi;
            let calls = 0;
            let captured;

            window.fetch = async (url, options) => {
                calls++;
                captured = options;

                return new Response(
                    JSON.stringify({detail: 'Unauthorized'}),
                    {status: 401}
                );
            };

            const response = await api.request('/api/test', {
                method: 'POST',
                body: 'test',
                cache: 'no-store'
            });

            const checks = {
                rawResponse: response instanceof Response,
                statusPreserved: response.status === 401,
                noRetry: calls === 1,
                optionsPreserved:
                    captured.method === 'POST' &&
                    captured.body === 'test' &&
                    captured.cache === 'no-store' &&
                    captured.credentials === 'same-origin'
            };

            window.fetch = (url, options) =>
                new Promise((resolve, reject) => {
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

            const outcome = promise => Promise.race([
                promise.then(
                    () => 'resolved',
                    error => error.name
                ),
                new Promise(resolve =>
                    setTimeout(() => resolve('not-aborted'), 1500)
                )
            ]);

            checks.timeout =
                await outcome(api.request('/api/slow', {
                    timeoutMs: 50
                })) === 'TimeoutError';

            const controller = new AbortController();

            const pending = api.request('/api/slow', {
                signal: controller.signal,
                timeoutMs: 10000
            });

            controller.abort();

            checks.externalAbort =
                await outcome(pending) === 'AbortError';

            const another = new AbortController();

            checks.combinedTimeout =
                await outcome(api.request('/api/slow', {
                    signal: another.signal,
                    timeoutMs: 50
                })) === 'TimeoutError';

            return checks;
        }
    """)

    for name, passed in results.items():
        assert passed, name
        print(f"PASS: {name}")

    browser.close()

print("API CLIENT TEST PASSED")
