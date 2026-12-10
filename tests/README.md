# Tests

All tests of agent-sandbox. Run them from the repo folder (`~/agent-sandbox`).

| Folder | What it tests | Needs | Run |
|---|---|---|---|
| `unit/` | Gateway parts without containers: allowlist merge (`unit_union_merge.py`), domain ports and protocols (`unit_domain_ports.py`), project DNS filter slots (`unit_project_slots.py`), network log (`unit_netlog.py`) | `python3` | `python3 tests/unit/<file>.py` (exit code 0 = passed) |
| `tui/` | The TUI, headless (Textual Pilot): navigation, sandboxes, rules, build, inputs, settings, network log | the TUI venv (`tui-python/.venv`) | `tui-python/.venv/bin/python tests/tui/run.py` (add `--podman` for the podman integration suite, or a word to run matching suites only) |
| `images/` | The startup scripts of the sandbox images: build-time checks, start order, no changes at run time | podman, `localhost/pi:latest` built | `tests/images/startup_scripts_test.sh` |
| `network/` | The network rules end to end: real sandboxes through the egress gateway against test servers | podman, the gateway and `localhost/pi:latest` built | `cd tests/network && python3 run_network_tests.py` (see `network/network_tests.md`) |

Each suite exits with code 0 only if every check passes, and removes what it
created (images, project folders, test allowlists).

`network/originals/` holds older versions of the network tests, kept for
reference; they are not run.
