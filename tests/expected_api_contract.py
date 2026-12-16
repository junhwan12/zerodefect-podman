"""Print a baseline snapshot after the three intentional automation route removals."""
import json
import sys


def expected(snapshot):
    schema = snapshot["openapi"]
    for method, path in [
        ("POST", "/automation/jobs/{job_id}/submit"),
        ("POST", "/automation/jobs/{job_id}/predict"),
        ("GET", "/automation/jobs/{job_id}"),
    ]:
        operations = schema["paths"].get(path, {})
        if method.lower() not in operations:
            continue
        operation = operations.pop(method.lower())
        if method == "POST":
            body = operation["requestBody"]["content"]["multipart/form-data"]["schema"]
            name = body["$ref"].split("/")[-1]
            assert name.startswith("Body_") and "_automation_jobs_" in name
            del schema["components"]["schemas"][name]
        if not operations:
            del schema["paths"][path]
        snapshot["routes"] = [
            route for route in snapshot["routes"]
            if not (route["path"] == path and route["methods"] == [method])
        ]
    return snapshot


if __name__ == "__main__":
    print(json.dumps(expected(json.load(sys.stdin)), ensure_ascii=False, sort_keys=True, indent=2))
