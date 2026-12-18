"""Explicit synthetic scenarios used by the local Pursuit control room."""

import pursuit_core as core


def wedding():
    event = core.Event("winter-wedding-synthetic", (
        core.Activity("arrival", 20, 900, (900, 1000)),
        core.Activity("photos", 20, 920, (920, 1100), deps=("arrival",), resources=("photographer",)),
        core.Activity("ceremony", 15, 940, (940, 1100), deps=("photos",)),
        core.Activity("catering", 30, 1100, (1100, 1130), core.State.STARTED, resources=("kitchen",)),
        core.Activity("speeches", 15, 1130, (1130, 1160), deps=("catering",), change_prohibited=True),
        core.Activity("teardown", 10, 1200, (1200, 1220), resources=("venue",), change_prohibited=True),
    ), (("photographer", 900, 1100), ("kitchen", 1100, 1130), ("venue", 1200, 1220)))
    owners = {"arrival": "shuttle", "photos": "photographer", "ceremony": "coordinator",
              "catering": "caterer", "speeches": "couple", "teardown": "venue_manager"}
    return event, owners

