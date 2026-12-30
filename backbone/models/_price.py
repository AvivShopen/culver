"""What a call to a model costs, and what it can cost at most. The cost limit of a request rests on these sums."""
import json

from ..budget import Stop

HIDDEN = 2000  # tokens a service adds to a request on its own, such as instructions about the form of the reply; a generous guess
SHORTEST = 1000  # tokens; thinking counts too, so a reply that may be no longer than this is most likely cut off


class Price:
    """Dollars per million tokens, as (input, output)."""

    def __init__(self, price, longest_reply):
        (self.read, self.write), self.longest_reply = price, longest_reply

    def of(self, tokens_read, tokens_written):
        return (tokens_read * self.read + tokens_written * self.write) / 1e6

    def reading(self, *texts, more=0):
        """The most that sending these texts can cost. Counted as one token per byte: far too many, but never too few."""
        return self.of(sum(len(t.encode("utf-8", "replace")) for t in texts) + HIDDEN + more, 0)

    def _request(self, system, transcript, schema):
        # The form counts twice, because the service may describe it to the model in its own words.
        return self.reading(system, transcript, json.dumps(schema) * 2)

    def most(self, system, transcript, schema):
        return self._request(system, transcript, schema) + self.of(0, self.longest_reply)

    def room(self, most, system, transcript, schema):
        """How many tokens a reply may have, so that the call stays under this many dollars."""
        if most is None or not self.write:
            return self.longest_reply
        room = (most - self._request(system, transcript, schema)) * 1e6 / self.write
        tokens = min(self.longest_reply, int(room + 1e-6))  # without the addition, 700 can come out as 699.9999999
        if tokens < min(SHORTEST, self.longest_reply):
            raise Stop("limit", f"stopped at the cost limit: the ${most:.4f} that is left may not pay for another reply of the model")
        return tokens
