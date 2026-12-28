"""A phone made of numbers: charger with its own battery current, load, USB port."""


class Phone:
    def __init__(self, soc=60.0, load_mw=1500, adapter_mw=7500, capacity_mah=3000):
        self.soc, self.load_mw, self.adapter_mw = soc, load_mw, adapter_mw
        self.cap = capacity_mah
        self.charge = 1950          # mA, 0 = charging switched off
        self.external = True
        self.temp = 30.0
        self.ma = 0.0

    @property
    def mv(self):
        return 3450 + 9 * self.soc

    def run(self, dt):
        left = ((self.adapter_mw * 0.9 if self.external else 0) - self.load_mw) / self.mv * 1000
        self.ma = min(left, self.charge if self.soc < 100 else 0)      # the battery helps out when it is not enough
        self.soc = max(0.0, min(100.0, self.soc + self.ma * dt / 3600 / self.cap * 100))

    def reading(self):
        return {"soc": int(self.soc), "status": "", "current_ma": self.ma, "voltage_mv": self.mv,
                "temp": self.temp, "external": self.external, "usb": int(self.external), "input_mv": 5000}


def simulate(phone, control, hours, dt=4.0, each=None):
    log = []
    t = 0.0
    while t < hours * 3600:
        if each:
            each(phone, t)
        out = control.step(phone.reading(), dt)
        if out is not None and phone.external:
            phone.charge = out
        phone.run(dt)
        log.append((t, phone.soc, phone.ma, control.mode))
        t += dt
    return log
