"""Export the HTTP contract without starting the application or contacting services.

Run in a fresh process with PYTHONPATH pointing at the desired serving/api tree.
The OpenAPI schema and non-schema routes (e.g. internal Grafana auth) are retained.
"""
import json

from fastapi.routing import APIRoute
from main import app


def dependency_tree(dependant):
    return [
        {
            "name": getattr(item.call, "__name__", type(item.call).__name__),
            "dependencies": dependency_tree(item),
        }
        for item in dependant.dependencies
    ]


def iter_api_routes():
    try:
        from fastapi.routing import iter_route_contexts
    except ImportError:
        iter_route_contexts = None

    if iter_route_contexts is not None:
        for route in iter_route_contexts(app.routes):
            if isinstance(route.original_route, APIRoute):
                yield route
        return

    for route in app.routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "effective_route_contexts"):
            for context in route.effective_route_contexts():
                if isinstance(context.original_route, APIRoute):
                    yield context


routes = []
for route in iter_api_routes():
    routes.append({
        "path": route.path,
        "methods": sorted(route.methods),
        "name": route.name,
        "status_code": route.status_code,
        "include_in_schema": route.include_in_schema,
        "dependencies": dependency_tree(route.dependant),
    })

assert routes, "No API routes discovered"
print(json.dumps({
    "openapi": app.openapi(),
    "routes": sorted(routes, key=lambda row: (row["path"], row["methods"])),
}, ensure_ascii=False, sort_keys=True, indent=2))
