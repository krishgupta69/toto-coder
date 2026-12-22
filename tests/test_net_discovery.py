"""What a worker believes from an mDNS announcement: only a sane coordinator on this network."""

import pytest

from toto.net.discovery import Announcement, found_from

GOOD = {"id": "c-0123456789ab", "name": "omen"}


def test_a_good_announcement_gives_an_address() -> None:
    found = found_from(GOOD, ["192.168.1.5"], 47821)

    assert found is not None
    assert found.url == "https://192.168.1.5:47821"
    assert found.coordinator_id == "c-0123456789ab"


@pytest.mark.parametrize(
    ("properties", "addresses"),
    [
        (GOOD, ["8.8.8.8"]),  # would send the worker to the internet
        (GOOD, ["127.0.0.1"]),  # would point it at itself
        ({"id": "not an id", "name": "omen"}, ["192.168.1.5"]),
        ({"id": "c-0123456789ab", "name": "omen\x1b[31m"}, ["192.168.1.5"]),
        ({"name": "omen"}, ["192.168.1.5"]),
    ],
)
def test_odd_announcements_are_ignored(properties: dict[str, str], addresses: list[str]) -> None:
    assert found_from(properties, addresses, 47821) is None


async def test_nothing_is_announced_for_a_coordinator_only_this_computer_can_reach() -> None:
    announcement = await Announcement.start(object(), "127.0.0.1", 47821)

    await announcement.stop()  # nothing to stop, and no error
