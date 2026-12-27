from src.base.auth import TokenService
from src.models.inventory import StockKey
from src.service.eval_setup import EvalSetupService
from tests.unit.fakes import FakeCounter, FakeRegistry, FakeRepository

KEY = StockKey("s1", "p1")


async def test_seeds_resets_the_counter_and_mints_distinct_users() -> None:
    repository, counter, rooms = FakeRepository(), FakeCounter(), FakeRegistry()
    tokens = TokenService("test-jwt-secret-of-sufficient-length", 60)
    counter.values[KEY] = 0

    users = await EvalSetupService(repository, counter, rooms, tokens).setup(KEY, 9, 3)

    assert repository.seeded == [(KEY, 9)]
    assert counter.values[KEY] == 9
    assert rooms.flash == {"s1:p1": True}
    assert len({user.id for user in users}) == 3
    assert [tokens.verify(user.token) for user in users] == [user.id for user in users]
