"""In-memory game sessions. A game lives for one conversation; nothing is
persisted (a restart ends in-flight games, and the page says so)."""

import secrets
import time
from collections import OrderedDict

from .game import Game

TTL_S = 60 * 60
MAX_GAMES = 500


class GameStore:
    def __init__(self, clock=time.time):
        self._games: "OrderedDict[str, tuple[Game, float]]" = OrderedDict()
        self._clock = clock

    def create(self) -> tuple[str, Game]:
        self._evict()
        now = self._clock()
        game_id = secrets.token_urlsafe(16)
        game = Game.new(secrets.randbelow(2**31), now)
        self._games[game_id] = (game, now)
        return game_id, game

    def get(self, game_id: str) -> Game | None:
        self._evict()
        entry = self._games.get(game_id)
        return entry[0] if entry else None

    def _evict(self) -> None:
        now = self._clock()
        for key in [k for k, (_, born) in self._games.items() if now - born > TTL_S]:
            del self._games[key]
        while len(self._games) >= MAX_GAMES:
            self._games.popitem(last=False)  # drop the oldest

    def __len__(self) -> int:
        return len(self._games)
