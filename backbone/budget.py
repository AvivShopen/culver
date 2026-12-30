"""What a run may still spend, in time and in money. The limits hold for the whole run, however often it is resumed."""
import threading
import time

ROUNDING = 1e-9  # dollars; adding up .03 and .07 does not give exactly .1


class Stop(Exception):
    """Ends a run from wherever it is, with this status and reason."""
    cost = 0.0


class Budget:
    """Money is set aside before a call starts and settled when it ends. So a call that is cut off, by the time limit or by
    a crash, stays counted at the most it can have cost, and a run that is resumed cannot spend that money again."""

    def __init__(self, limits, note):
        self.limits = limits
        self.note = note  # note(dollars, settle) tells the store, which answers with the total if it knows one
        self.start, self.spent = time.monotonic(), 0.0
        self.dearest = {}  # the dearest call so far to each source and to the model
        self.lock = threading.Lock()  # calls can run side by side

    def go_on_from(self, spent, seconds):
        self.spent, self.start = spent, self.start - seconds

    def seconds(self):
        return time.monotonic() - self.start

    def left(self):
        return self.limits.seconds - self.seconds()

    def money_left(self):
        left = self.limits.cost_usd - self.spent
        return left if left > ROUNDING else 0.0

    def guess(self, name):
        """What a call may cost if nobody can say. It can be wrong: the first call, or one dearer than all before."""
        return self.dearest.get(name, 0.0)

    def pay(self, name, most, call, *args):
        """Make a call that returns a value and its cost, unless its most does not fit any more."""
        if self.left() <= 0:
            raise Stop("limit", f"stopped after {self.limits.seconds} seconds")
        with self.lock:
            if self.spent + most > self.limits.cost_usd + ROUNDING:
                raise Stop("limit", f"stopped at the cost limit of ${self.limits.cost_usd}: ${self.spent:.4f} is spent "
                                    f"and the next step can cost up to ${most:.4f}")
            self._count(most, settle=False)
        cost = most
        try:
            value, cost = call(*args)
            return value
        except Exception as e:
            said = getattr(e, "cost", None)
            cost = most if said is None else said  # an error that does not say what it cost counts at its most
            raise
        finally:
            with self.lock:
                self.dearest[name] = max(self.guess(name), cost)
                self._count(cost - most, settle=True)

    def _count(self, dollars, settle):
        if dollars:
            total = self.note(dollars, settle)
            self.spent = self.spent + dollars if total is None else total
