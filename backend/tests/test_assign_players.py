"""A player can take only one of the four positions of a match."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.v1.routers.matches import assign_players_to_match


def _db():
    return SimpleNamespace(
        match=SimpleNamespace(find_unique=AsyncMock(return_value={"id": "m", "metadata": "{}"}), update=AsyncMock()),
        playertracking=SimpleNamespace(update_many=AsyncMock()),
        matchplayer=SimpleNamespace(upsert=AsyncMock()),
    )


def _assign(db, *members):
    return asyncio.run(assign_players_to_match("m", {f"p{i}": m for i, m in enumerate(members)}, None, db))


def test_four_different_players_are_saved():
    db = _db()
    assert _assign(db, "a", "b", "c", "d")["assigned"] == 4
    teams = [c.kwargs["data"]["create"]["teamNumber"] for c in db.matchplayer.upsert.await_args_list]
    assert teams == [1, 1, 2, 2]


@pytest.mark.parametrize("members", [("a", "a", "c", "d"), ("a", "b", "a", "d"), ("a", "a", "a", "a")])
def test_repeated_player_is_rejected_and_nothing_is_saved(members):
    db = _db()
    with pytest.raises(HTTPException) as err:
        _assign(db, *members)
    assert err.value.status_code == 422 and "more than once" in err.value.detail
    db.match.update.assert_not_awaited()
    db.matchplayer.upsert.assert_not_awaited()
