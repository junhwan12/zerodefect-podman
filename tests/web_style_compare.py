from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from itertools import product
from playwright.sync_api import sync_playwright


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}/"

WIDTHS = (
    390, 600, 720, 768, 900, 901,
    1180, 1250, 1440, 1600, 1601, 1920
)

PANELS = (
    "panel-inspect", "panel-history", "panel-monitor",
    "panel-training", "panel-lots", "panel-lines",
    "panel-invite", "panel-workspaces"
)

PROPS = """
display position visibility width height
min-width max-width min-height max-height
margin padding gap row-gap column-gap
grid-template-columns grid-template-rows
align-items justify-content flex-direction flex-wrap
flex border border-radius background-color color
font-size font-weight line-height overflow
overflow-x overflow-y top right bottom left
box-shadow outline outline-offset
--sidebar-width --aux-width --console-header-height
""".split()


def configure(page, width, theme, sidebar, aux, panel):
    page.set_viewport_size({"width": width, "height": 1080})
    page.mouse.move(0, 0)

    page.evaluate("""
        ({theme, sidebar, aux, panel, panels}) => {
            document.activeElement?.blur();
            document.documentElement.dataset.theme = theme;

            const main = document.getElementById('inspection-screen');
            main.style.removeProperty('display');

            main.classList.toggle('sidebar-collapsed', sidebar);
            main.classList.toggle('aux-collapsed', aux);

            panels.forEach(id => {
                const el = document.getElementById(id);
                if (!el) throw Error('Missing panel: ' + id);
                el.hidden = id !== panel;
            });

            window.scrollTo(0, 0);
        }
    """, dict(
        theme=theme, sidebar=sidebar, aux=aux,
        panel=panel, panels=PANELS
    ))


def snapshot(page):
    return page.evaluate("""
        props => Array.from(document.querySelectorAll(
            'header.console-header, header.console-header *, main.console-shell, main.console-shell *'
        )).map((el, i) => {
            const css = getComputedStyle(el);
            const r = el.getBoundingClientRect();

            return {
                element: el.id || `${el.tagName}:${i}`,
                rect: [r.x, r.y, r.width, r.height],
                style: props.map(k => css.getPropertyValue(k))
            };
        })
    """, PROPS)


total = failures = 0


def compare(label, pages):
    global total, failures
    total += 1

    a, b = map(snapshot, pages)

    if a != b:
        failures += 1
        print("DIFFERENCE:", label)

        if len(a) != len(b):
            print("Element count:", len(a), len(b))

        for x, y in zip(a, b):
            if x != y:
                print("Element:", x["element"])
                if x["rect"] != y["rect"]:
                    print("Rect:", x["rect"], y["rect"])
                for k, old, new in zip(
                    PROPS, x["style"], y["style"]
                ):
                    if old != new:
                        print(k, old, "->", new)
                break

    if total % 64 == 0:
        print("Checked:", total, flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch()
    pages = []

    for version in ("before", "after"):
        page = browser.new_page()

        page.route(
            "**/*",
            lambda r: r.abort()
            if r.request.resource_type == "script"
            or not r.request.url.startswith(base)
            else r.continue_()
        )

        page.goto(
            base + version + "/serving/web/zerodefect-ui.html"
        )

        assert page.evaluate("""
            () => Array.from(
                document.querySelectorAll('link[rel="stylesheet"]')
            ).length > 0 &&
            Array.from(
                document.querySelectorAll('link[rel="stylesheet"]')
            ).every(el => el.sheet && el.sheet.cssRules.length)
        """), "CSS loading failed"

        page.add_style_tag(content="""
            * {
                transition: none !important;
                animation: none !important;
            }
        """)

        pages.append(page)

    for args in product(
        WIDTHS, ("light", "dark"),
        (False, True), (False, True), PANELS
    ):
        for page in pages:
            configure(page, *args)
        compare(args, pages)

    for width, theme in product(
        (901, 1180, 1600, 1920), ("light", "dark")
    ):
        for page in pages:
            configure(
                page, width, theme, False, True, "panel-inspect"
            )

            target = page.locator(
                "#console-sidebar [data-tab]:visible"
            ).first

            target.hover()
            assert target.evaluate("el => el.matches(':hover')")

        compare(("hover", width, theme), pages)

        for page in pages:
            page.mouse.move(0, 0)
            page.keyboard.press("Tab")
            target = page.locator(
                "#console-sidebar [data-tab]:visible"
            ).first
            target.focus()
            assert target.evaluate(
                "el => el.matches(':focus-visible')"
            )

        compare(("focus", width, theme), pages)

    browser.close()

server.shutdown()

print("Total:", total)
print("Passed:", total - failures)
print("Differences:", failures)

raise SystemExit(1 if failures else 0)
