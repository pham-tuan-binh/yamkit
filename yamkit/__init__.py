"""yamkit: a simulated bimanual YAM on LiveKit Portal, and the peers around it.

This module: the LiveKit URL and tokens every participant uses, from the
environment, then `.env.local`, then `.env` at the project root.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from livekit import api

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env.local")
load_dotenv(ROOT / ".env")


def url() -> str:
    return os.environ["LIVEKIT_URL"]


def token(identity: str, room: str | None = None) -> str:
    """A token for a Portal peer, from LIVEKIT_API_KEY / LIVEKIT_API_SECRET.

    Portal sets its role attributes and stores the robot's schema as a
    participant data blob: both need can_update_own_metadata. Data blobs have
    no grant of their own; the server needs `enable_participant_data_blob`
    (on in LiveKit Cloud).
    """
    grants = api.VideoGrants(
        room_join=True,
        room=room or os.environ["LIVEKIT_ROOM"],
        can_publish=True,
        can_subscribe=True,
        can_publish_data=True,
        can_update_own_metadata=True,
    )
    return api.AccessToken().with_identity(identity).with_grants(grants).to_jwt()
