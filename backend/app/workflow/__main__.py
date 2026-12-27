"""Re-run a saved alert bundle from a file without the web server."""

import argparse
import asyncio
import json
from pathlib import Path

from . import Bundle, investigate
from .contracts import TOOLS
from .model import GeminiAdapter
from .scenarios import HUBS, SCENARIOS, simulate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument("--bundle", type=Path)
    origin.add_argument("--simulate", choices=SCENARIOS)
    parser.add_argument("--hub", choices=HUBS, default="MEM")
    parser.add_argument("--hide-quota", action="store_true")
    parser.add_argument(
        "--gemini",
        action="store_true",
        help="Send scoped observations to configured Gemini model",
    )
    parser.add_argument(
        "--with-plan",
        action="store_true",
        help="Run the read-only remediation workflow after diagnosis",
    )
    parser.add_argument(
        "--export-dir",
        type=Path,
        help="Write the report, package, review Markdown and event history",
    )
    args = parser.parse_args()
    if args.export_dir and not args.with_plan:
        parser.error("--export-dir requires --with-plan")
    if args.bundle:
        try:
            bundle = Bundle.model_validate_json(args.bundle.read_bytes())
            if set(bundle.observations) - set(TOOLS):
                raise ValueError()
        except (OSError, ValueError):
            parser.error(
                "Expected an accessible JSON bundle with supported observation sources."
            )
    else:
        bundle = simulate(args.simulate, args.hub, args.hide_quota)
    model = GeminiAdapter.from_env(timeout_seconds=6) if args.gemini else None
    result = asyncio.run(investigate(bundle.alert, bundle, model=model))
    result["source"] = "Snapshot" if args.bundle else "Simulation"
    if args.with_plan:
        from .remediation.routes import plan_offline

        package, markdown, visits = plan_offline(result, model)
        if args.export_dir:
            directory = args.export_dir / result["id"]
            directory.mkdir(mode=0o700, parents=True, exist_ok=False)
            for name, obj in (
                ("report", result),
                ("package", package),
                ("events", visits),
            ):
                (directory / f"{name}.json").write_text(
                    json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False)
                    + "\n",
                    encoding="utf-8",
                )
            (directory / "package.md").write_text(markdown, encoding="utf-8")
        result = {"report": result, "plan": package}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
