"""manual_drive.py
--------------
Drive the fixture site by hand, one ref at a time, with no model involved.

If this script cannot complete "sign up and reach pricing", the model cannot
either — a failure here is the browser's or the refs' fault, never the model's.

    python scripts/manual_drive.py            # starts its own server
    python scripts/manual_drive.py --url http://127.0.0.1:8765
    python scripts/manual_drive.py --break    # show what a dead ref looks like
    python scripts/manual_drive.py --persona elderly

Each landing is graded with the named persona, so the effect of the cookie
banner on that audience is visible without involving a model.

Exit code 0 means the final URL was /pricing.
"""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # runnable as `python scripts/manual_drive.py`
    sys.path.insert(0, str(REPO_ROOT))

from ui_auditer.agent import BrowserTools, RefNotFound, count_refs  # noqa: E402
from ui_auditer.extractor import Session  # noqa: E402
from ui_auditer.scorer import find_persona, load_all_personas, score  # noqa: E402
from tests.fixtures.site.server import make_server  # noqa: E402


def grade(tools: BrowserTools, persona: dict, label: str) -> None:
    """Print the grade this persona gives the page the agent just landed on."""
    result = score(tools.measure(), persona)
    line = f"   score [{label}] {result['grade']} ({result['overall_score']})"
    if result["dealbreakers_triggered"]:
        line += "  " + "; ".join(result["dealbreakers_triggered"])
    print(line)


def drive(base_url: str, limit: int, break_it: bool, persona: dict) -> int:
    with Session(timeout=20000) as session:
        tools = BrowserTools(session)
        tools.navigate(base_url + "/")
        grade(tools, persona, "entry page")

        candidates, kept = count_refs(tools.page, limit=limit)
        print(f"snapshot: {candidates} candidates -> {kept} refs (limit {limit})")
        for ref in tools.snapshot(limit=limit):
            print(f"   {ref['ref']}")

        print("\n1. dismiss the cookie banner")
        print("   url ->", tools.click("button:Accept#0"))
        grade(tools, persona, "banner dismissed")

        print("2. open signup from the hero link")
        print("   url ->", tools.click("link:Get started#0"))
        grade(tools, persona, "signup")

        print("3. fill the form (types into the labelled fields, not by CSS)")
        tools.type("textbox:Email#0", "agent@example.com")
        tools.type("textbox:Password#0", "secret1")
        print("   filled textbox:Email#0 and textbox:Password#0")

        print("4. submit")
        landed = tools.click("button:Create account#0")
        print("   url ->", landed)
        grade(tools, persona, "after submit")

        if break_it:
            print("\n5. deliberately dead ref (the week-3 failure mode)")
            try:
                tools.click("link:Pricing#9")
            except RefNotFound as exc:
                print("   RefNotFound:", exc)
                return 0

        ok = landed.endswith("/pricing")
        print(f"\n{'OK' if ok else 'FAILED'}: final URL {landed}")
        return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Drive the fixture site by hand.")
    parser.add_argument("--url", default=None, help="Use an already-running site.")
    parser.add_argument("--port", type=int, default=0, help="0 picks a free port.")
    parser.add_argument("--limit", type=int, default=60)
    parser.add_argument("--persona", default="elderly", help="Persona slug to grade with.")
    parser.add_argument("--break", dest="break_it", action="store_true",
                        help="Show the failure mode for a ref that does not resolve.")
    args = parser.parse_args()

    persona = find_persona(load_all_personas(), args.persona)
    print(f"persona: {persona['name']}")

    if args.url:
        return drive(args.url.rstrip("/"), args.limit, args.break_it, persona)

    server = make_server(args.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"fixture site: {server.base_url}\n")
    try:
        return drive(server.base_url, args.limit, args.break_it, persona)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
