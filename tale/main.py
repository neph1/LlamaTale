"""
Main startup class

'Tale' mud driver, mudlib and interactive fiction framework
Copyright by Irmen de Jong (irmen@razorvine.net)
"""
import argparse
import sys
from typing import Sequence

from . import __version__
from .tio import DEFAULT_SCREEN_DELAY
from .story import GameMode
from .driver import Driver


def main() -> None:
    """Console entry point for the 'tale-run' command."""
    run_from_cmdline(sys.argv[1:])


def run_from_cmdline(cmdline: Sequence[str]) -> None:
    """Run Tale from the commandline."""
    parser = argparse.ArgumentParser(description="""
        Tale framework %s game driver. Use this to launch a game and specify some settings.
        Sometimes the game will provide its own startup script that invokes this automatically.
        If it doesn't, refer to the options to see how to launch it manually instead.
        """ % __version__)
    parser.add_argument('-g', '--game', type=str, help='path to the game directory')
    parser.add_argument('--install', type=str, metavar='PACK.zip',
                        help='install a story pack zip into the stories folder, validate it, and exit')
    parser.add_argument('-d', '--delay', type=int, help='screen output delay for IF mode (milliseconds, 0=no delay)',
                        default=DEFAULT_SCREEN_DELAY)
    parser.add_argument('-m', '--mode', type=str, help='game mode, default=if', default="if", choices=["if", "mud"])
    parser.add_argument('-w', '--web', help='web browser interface (uses WebSocket)', action='store_true')
    parser.add_argument('-r', '--restricted', help='restricted mud mode; do not allow new players', action='store_true')
    parser.add_argument('-z', '--wizard', help='force wizard mode on if story character (for debug purposes)', action='store_true')
    parser.add_argument('-c', '--character', help='load a v2 character card as player (skips character builder)')
    parser.add_argument('--mcp', help='start the in-process MCP server so an agent can build/modify the story', action='store_true')
    parser.add_argument('--mcp-port', type=int, help='port for the MCP server (default 8765)', default=8765)
    parser.add_argument('--allow_python', help='allow running a story that contains Python code (stories from other people)',
                        action='store_true')
    args = parser.parse_args(cmdline)
    if args.install:
        from . import pack
        report = pack.install_pack(args.install)
        if not report["installed"]:
            print("Install failed: %s" % report["error"])
            sys.exit(1)
        print("Installed '%s' by %s (version %s) into %s" %
              (report["name"], report["author"], report["version"], report["path"]))
        for warning in report["warnings"]:
            print("Warning: %s" % warning)
        if report["contains_code"]:
            print("This story contains Python code by %s. It will not run unless you launch with --allow_python."
                  % report["author"])
        return
    if not args.game:
        parser.error("the -g/--game argument is required (unless --install is used)")
    # select the correct driver type, configure it, and start the story.
    game_mode = GameMode(args.mode)
    if game_mode == GameMode.IF:
        from .driver_if import IFDriver
        driver = IFDriver(screen_delay=args.delay, web=args.web, wizard_override=args.wizard, character_to_load=args.character)   # type: Driver
    elif game_mode == GameMode.MUD:
        from .driver_mud import MudDriver
        driver = MudDriver(args.restricted)
    else:
        raise ValueError("invalid game mode")
    driver.mcp_enabled = args.mcp
    driver.mcp_port = args.mcp_port
    driver.allow_python = args.allow_python
    driver.start(args.game)


if __name__ == "__main__":
    run_from_cmdline(sys.argv[1:])
