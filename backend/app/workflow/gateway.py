"""Level 02 hosted route allowlist, mirrored by hosting/pages.mjs."""

import re

RUN = r"(?:INC-[A-F0-9]{10}|[a-f0-9]{20})"
PLAN = r"PLAN-[A-F0-9]{12}"
READ = re.compile(
    rf"/api/(?:runs/{RUN}/plans|plans/{PLAN}(?:/events(?:/[0-9]{{1,9}})?|/export/(?:md|json))?)"
)
POST = re.compile(rf"/api/(?:runs/{RUN}/plans|plans/{PLAN}/decisions|ingest|replay)")


def permitted(path, method):
    return bool(
        (method == "GET" and READ.fullmatch(path))
        or (method == "POST" and POST.fullmatch(path))
    )
