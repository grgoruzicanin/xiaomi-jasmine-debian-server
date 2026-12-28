"""Turns key events into gestures. No I/O: see panel.py."""

POWER, UP, DOWN = "power", "up", "down"


class Buttons:
    """feed() takes key changes, poll() the time; both return gestures:
    'tap' (power), 'shutdown', 'up', 'down', 'battery' (volume up held),
    'maintenance'."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.down = {}          # key -> time pressed
        self.used = set()       # presses that already caused something
        self.both_at = None

    def feed(self, key, pressed, now):
        out = []
        if pressed:
            if key in self.down:
                return out
            self.down[key] = now
            if UP in self.down and DOWN in self.down and self.both_at is None:
                self.both_at = now
                self.used |= {UP, DOWN}
            return out
        since = self.down.pop(key, None)
        if since is None:
            return out
        if key in (UP, DOWN):
            self.both_at = None
        if key in self.used:
            self.used.discard(key)
            return out
        # Power with a volume button is a bootloader or reset combination
        if key == POWER:
            if UP not in self.down and DOWN not in self.down:
                out.append("tap")
        else:
            out.append(key)
        return out

    def poll(self, now):
        out = []
        if self.both_at is not None and now - self.both_at >= self.cfg["buttons.maintenance_hold"] \
                and POWER not in self.down:
            self.both_at = None
            out.append("maintenance")
        t = self.down.get(POWER)
        if t is not None and POWER not in self.used and now - t >= self.cfg["buttons.long_press"] \
                and UP not in self.down and DOWN not in self.down:
            self.used.add(POWER)
            out.append("shutdown")
        t = self.down.get(UP)
        if t is not None and UP not in self.used and now - t >= self.cfg["buttons.battery_hold"] \
                and POWER not in self.down and DOWN not in self.down:
            self.used.add(UP)
            out.append("battery")
        return out

    def next_deadline(self):
        """When poll() has to run next, None when nothing is held."""
        t = []
        if self.both_at is not None:
            t.append(self.both_at + self.cfg["buttons.maintenance_hold"])
        if POWER in self.down and POWER not in self.used:
            t.append(self.down[POWER] + self.cfg["buttons.long_press"])
        if UP in self.down and UP not in self.used and POWER not in self.down:
            t.append(self.down[UP] + self.cfg["buttons.battery_hold"])
        return min(t) if t else None
