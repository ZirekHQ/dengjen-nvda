"""Command line of the disposable Windows guest: `python3 -m scripts.winvm <command>`."""

import argparse
import signal
import sys
from datetime import datetime
from pathlib import Path

from scripts.winvm import commands
from scripts.winvm.manifest import WINVM_DIR, WinvmError, fingerprint, load
from scripts.winvm.store import Store
from scripts.winvm.suites import SUITES


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m scripts.winvm", description="Disposable Windows test guest."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("up", help="start a clean guest to look at")
    test = sub.add_parser(
        "test", help="run a suite in a clean guest; other options go to pytest"
    )
    test.add_argument("suite", choices=sorted(SUITES))
    test.add_argument(
        "--cpu",
        default="",
        metavar="MODEL",
        help="QEMU processor model, such as Nehalem (no AVX); default: the host's",
    )
    sub.add_parser("down", help="stop the guest and delete its disk")
    sub.add_parser("rebuild", help="build a new base from the tracked inputs")
    destroy = sub.add_parser("destroy", help="delete the guest and its base")
    destroy.add_argument(
        "--iso", action="store_true", help="also delete the cached Windows image"
    )
    return parser


def _dispatch(
    options: argparse.Namespace, extra: list[str], ctx: commands.Context
) -> int:
    if options.command == "test":
        return commands.test(ctx, options.suite, extra)
    if options.command == "destroy":
        commands.destroy(ctx, options.iso)
    else:
        {"up": commands.up, "down": commands.down, "rebuild": commands.rebuild}[
            options.command
        ](ctx)
    return 0


def _context(command: str, cpu: str) -> commands.Context:
    # Cleanup must work even when a guest file is unreadable.
    inputs = "" if command in ("down", "destroy") else fingerprint()
    store = Store(Path.home() / ".local/share/dengjen-winvm")
    today = datetime.now().astimezone().date()
    return commands.Context(load(), inputs, store, WINVM_DIR.parents[1], today, cpu)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    options, extra = parser.parse_known_args(argv)
    if extra and options.command != "test":
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    try:
        return _dispatch(
            options, extra, _context(options.command, getattr(options, "cpu", ""))
        )
    except (WinvmError, OSError) as error:
        print(f"winvm: {error}", file=sys.stderr)
        return 2


def _stop(signum: int, _frame: object) -> None:
    sys.exit(128 + signum)


def handle_stop_signals() -> None:
    """Run the cleanup that removes the guest on a stop signal; `nohup` keeps its effect."""
    signal.signal(signal.SIGTERM, _stop)
    if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
        signal.signal(signal.SIGHUP, _stop)


if __name__ == "__main__":
    handle_stop_signals()
    sys.exit(main())
