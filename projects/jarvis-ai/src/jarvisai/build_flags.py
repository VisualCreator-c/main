"""Build channel flag. Read by ``jarvisai.context_testing.gate`` (the ONLY consumer).

``development`` - the developer-only LLM Context Testing feature may be active.
``production``  - the feature is inert: no UI, no stored override applied, no runtime effect.

Change it with ``python scripts/build_channel.py set production`` and verify a release tree with
``python scripts/build_channel.py check-release``. Environment variables and settings files can never
turn the feature ON; see docs/DEVELOPER_CONTEXT_TESTING.md.
"""
BUILD_CHANNEL = "development"

SHOW_MAX_TIER = False
