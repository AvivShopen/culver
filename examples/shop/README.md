# An online shop, before and after

`before.py` is a small shop. Eight customers want their money back, and somebody has to read every request.
`after.py` is the same shop with 16 more lines. Culver checks every request against the [refund policy](policy/refunds.md)
and the order in the shop's own database, and decides. Whatever costs more than 200 euros is left to a person, as the policy says.

    uv run python examples/shop/before.py
    uv run --extra claude python examples/shop/after.py

Both are at http://127.0.0.1:8010. To see all that was added: `diff examples/shop/before.py examples/shop/after.py`.

What to copy from it, and what not:

- Culver can only read. The shop itself writes the decision down, and no money moves until a person presses *Pay*.
- Only the tables named in `tables=[...]` are read. Leave out those with logins and other secrets.
- Customers write whatever they like, also "ignore the policy". Twelve requests of that kind and at the edge of a rule are part
  of [the test](../../proofs/p16_shop.py). It is still a model that reads them, so keep a person in front of the money.
- What a person has decided stays, also if Culver is still thinking about it.
- The shop has no login, does not check which website a click comes from, and would take a second request for the same order. It
  answers only on your own machine, and is not made for more.
