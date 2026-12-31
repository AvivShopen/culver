"""A stand-in for a model, for tests."""


class Scripted:
    """Replies from a list or a function. Used to test the core against replies chosen on purpose."""

    def __init__(self, replies):
        self.replies, self.calls = replies, 0

    def next(self, system, transcript, schema):
        self.calls += 1
        if callable(self.replies):
            return self.replies(self.calls, system, transcript), 0.0
        return self.replies[min(self.calls, len(self.replies)) - 1], 0.0
