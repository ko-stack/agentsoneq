"""Entry point of `python -m agentsoneq` and of the agentsoneq launcher."""
import sys


def main() -> int:
    """Run the command line and return its exit code. The `hook` and `here` commands take a short path that skips the CLI imports;
    a config error ends it silently with 0, so a hook never breaks the agent."""
    if sys.argv[1:2] == ["hook"]:
        # Runs before and after every tool call of every agent: load as little as possible.
        from . import config, hooks
        try:
            cfg = config.load()
        except config.ConfigError:
            return 0
        return hooks.main(cfg)
    if sys.argv[1:] == ["here"]:
        # Herdr's tab bar runs it every second: the same short path.
        from . import config, here
        try:
            cfg = config.load()
        except config.ConfigError:
            return 2
        return here.run(cfg)
    from .cli import main as cli_main
    return cli_main()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
