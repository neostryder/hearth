# Contributing

Hearth targets Python 3.9 or newer and uses only the standard library. The unit tests live in `tests/test_*.py`.

Run them with `python3 -m unittest discover -s tests`. `tests/install-test.sh` and `tests/e2e.sh` need Linux. `tests/install-macos-test.sh` needs macOS.

Keep a change small, and do not add a dependency. Match the surrounding style. A change to who can open the socket, who can approve, or which action runs needs a test that states the new rule.
