"""How many first operators look: react to a new Site by creating its objects, one by one.

It works until it stops halfway. After a restart the first create answers 409 Conflict, the
handler gives up, and nothing ever creates the rest.
"""

import json
import os

from controller import GROUP, ApiError, Kube, children

SITES = f"/apis/{GROUP}/namespaces/sites/sites"


def on_added(kube: Kube, site: dict) -> None:
    for path, wanted in children(site):
        kube.open("POST", path.rsplit("/", 1)[0], wanted).close()
        print(f"created {wanted['kind']} {wanted['metadata']['name']}")
        kube.wrote(path)


def main() -> None:
    kube = Kube(crash_after=int(os.environ.get("CRASH_AFTER_WRITE", "0")))
    print("started")
    with kube.open("GET", SITES + "?watch=1", timeout=3600) as events:
        for line in events:  # a new watch first replays every existing Site as ADDED
            event = json.loads(line)
            if event["type"] == "ADDED":
                try:
                    on_added(kube, event["object"])
                except ApiError as error:
                    print(f"giving up on {event['object']['metadata']['name']}: {error}")


if __name__ == "__main__":
    main()
