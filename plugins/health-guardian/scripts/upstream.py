"""Read public repository metadata. A difference is a review request."""
import json
import re
import sys
from urllib.request import Request, build_opener, HTTPRedirectHandler

BASE = "https://api.github.com/repos/affaan-m/ECC"
PIN = "794513ac4b188d2bca645a9e44e258c89c8ba92e"
SOURCES = {"pubmed-search": "skills/scientific-db-pubmed-database",
           "literature-review": "skills/scientific-thinking-literature-review"}


class FixedOrigin(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(suffix):
    req = Request(BASE + suffix, headers={"User-Agent": "health-guardian-source-review/0.1"})
    with build_opener(FixedOrigin()).open(req, timeout=15) as response:
        body = response.read(12000001)
    if len(body) > 12000000:
        raise ValueError("size")
    return json.loads(body)


def sha(s):
    if not isinstance(s, str) or not re.fullmatch("[0-9a-f]{40}", s):
        raise ValueError("invalid revision")
    return s


def trees(rev, fetch):
    obj = fetch("/git/trees/" + sha(rev) + "?recursive=1")
    if obj.get("truncated") is not False:
        raise ValueError("incomplete tree")
    result = {}
    for item in obj["tree"]:
        if item["path"] in SOURCES.values() and item["type"] == "tree":
            if item["path"] in result:
                raise ValueError("duplicate path")
            result[item["path"]] = sha(item["sha"])
    if set(result) != set(SOURCES.values()):
        raise ValueError("missing source")
    return result


def compare(fetch=get):
    head = sha(fetch("/commits/main")["sha"])
    previous = trees(PIN, fetch)
    current = previous if head == PIN else trees(head, fetch)
    return {"baseline": PIN, "revision": head, "methods": {
        name: {"status": "unchanged" if current[path] == previous[path] else "review",
               "directory": path, "tree": current[path]} for name, path in SOURCES.items()}}


if __name__ == "__main__":
    try:
        if len(sys.argv) != 1:
            raise ValueError("no arguments allowed")
        print(json.dumps(compare()))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print('{"status":"unknown","error":"could not verify both public sources"}')
        sys.exit(2)
