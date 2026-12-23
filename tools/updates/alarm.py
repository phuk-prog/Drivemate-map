#!/usr/bin/env python3
"""One GitHub issue per problem: opened when it starts, closed when it is over. GitHub emails the owner for both.

alarm.py raise TITLE BODY.md     opens the issue, or adds a comment if it is open already
alarm.py clear TITLE BODY.md     closes it, if there is one
alarm.py keep TITLE BODY.md      an issue whose text is replaced each time (the weekly list of likely map mistakes)

Needs GH_TOKEN and GITHUB_REPOSITORY.
"""
import json
import os
import subprocess
import sys

LABEL = "map-alarm"


def gh(*args, **kw):
    return subprocess.run(["gh", *args, "--repo", os.environ["GITHUB_REPOSITORY"]], check=True, capture_output=True, text=True, **kw).stdout


def find(title, run=gh):
    found = json.loads(run("issue", "list", "--label", LABEL, "--state", "open", "--limit", "100", "--json", "number,title"))
    return next((i["number"] for i in found if i["title"] == title), None)


def main(what, title, body, run=gh):
    number = find(title, run)
    if what == "clear":
        if number:
            run("issue", "comment", str(number), "--body-file", body)
            run("issue", "close", str(number))
    elif number is None:
        run("label", "create", LABEL, "--color", "B3261E", "--description", "Raised and cleared by the map jobs", "--force")
        owner = os.environ["GITHUB_REPOSITORY"].split("/")[0]
        run("issue", "create", "--title", title, "--body-file", body, "--label", LABEL, "--assignee", owner)
    elif what == "keep":
        run("issue", "edit", str(number), "--body-file", body)
    else:
        run("issue", "comment", str(number), "--body-file", body)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("raise", "clear", "keep"):
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
