import sys

try:
    from .cli import main
except ModuleNotFoundError as e:
    raise SystemExit(
        f"tracetrk: missing dependency {e.name!r} for this Python ({sys.executable}). "
        "Install with: python3 -m pip install --user ."
    )

if __name__ == "__main__":
    main()
