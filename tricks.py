# -*- coding: utf-8 -*-
"""Minimal MatchTricks helper for JISAN BR Rank Glory."""

import random
import time
from typing import Optional

# Common UDP / RUDP command IDs used in Free Fire BR
CMD_FIRE            = 104
CMD_STOP_FIRE       = 105
CMD_DEAD            = 107
CMD_MATCH_END       = 103
CMD_GIN_CHECK_INFO  = 200   # approximate / placeholder
MSG_KEY_GIN_CHECK   = 0x47  # placeholder key

class MatchTricks:
    """Simple anti-AFK / fire helper used by br_engine."""

    def __init__(self, account_id=None, udp_key=None, fire_cmd=CMD_FIRE, **kwargs):
        self.account_id = account_id
        self.udp_key = udp_key
        self.fire_cmd = fire_cmd
        self.last_fire = 0.0
        self.fire_interval = random.uniform(1.8, 3.5)

    def should_fire(self) -> bool:
        now = time.time()
        if now - self.last_fire >= self.fire_interval:
            self.last_fire = now
            self.fire_interval = random.uniform(1.8, 3.5)
            return True
        return False

    def next_action(self) -> Optional[str]:
        if self.should_fire():
            return "fire"
        return None
