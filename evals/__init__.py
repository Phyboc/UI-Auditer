"""Evaluation harness for the browser agent.

The harness is deliberately outside ``ui_auditer``: it drives the real agent
against the fixture site, but it is development tooling, not part of the
installed CLI.
"""