"""Local AUREX CLI."""

import argparse
import json

from aurex.challengers.rules import EvidencePresenceChallenger
from aurex.engine import AurexEngine
from aurex.protocol import ChallengeRequest


def main() -> None:
    parser = argparse.ArgumentParser(prog="aurex")
    parser.add_argument("claim")
    parser.add_argument("--request-id", default="local")
    args = parser.parse_args()
    request = ChallengeRequest(request_id=args.request_id, claim=args.claim)
    results = AurexEngine([EvidencePresenceChallenger()]).evaluate(request)
    print(json.dumps([item.model_dump(mode="json") for item in results], indent=2))


def sax_main() -> None:
    """Local SAX.OS entry point."""
    import sys

    if len(sys.argv) == 1 or sys.argv[1] in ("--help", "-h"):
        print("SAX.OS — VALEXII.AI")
        print("Usage:")
        print("  sax dispater --help")
        print("  sax status")
        return

    command = sys.argv[1]

    if command == "status":
        print("SAX.OS local beta")
        print("DISPATER=AVAILABLE")
        print("PAID_INFERENCE=DISABLED")
        print("FINANCIAL_AUTHORITY=NONE")
        print("PRODUCTION=HOLD")
        return

    if command == "dispater":
        from aurex.dispater_demo import main as dispater_main

        sys.argv = [sys.argv[0], *sys.argv[2:]]
        dispater_main()
        return

    raise SystemExit(f"Unknown SAX.OS command: {command}")


if __name__ == "__main__":
    main()
