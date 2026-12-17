"""``get`` is GetFunction: readers use ``Configuration``, not the body."""

from __future__ import annotations

from botocore.exceptions import ClientError

from lambwright.services.gateway import BotocraftGateway


class _Environment:
    def __init__(self, variables: dict[str, str]) -> None:
        self.Variables = variables


class _Configuration:
    """Version settings. These live under ``Configuration``, not on the body."""

    def __init__(
        self, *, memory: int = 256, environment: _Environment | None = None
    ) -> None:
        self.MemorySize = memory
        self.Timeout = 3
        self.Version = "$LATEST"
        self.ImageConfigResponse = None
        self.EphemeralStorage = None
        self.Environment = environment
        self.VpcConfig = None


class _Body:
    """A GetFunction body. It has no ``MemorySize`` of its own."""

    def __init__(self, configuration: _Configuration) -> None:
        self.Configuration = configuration
        self.ImageConfigResponse = None
        self.EphemeralStorage = None
        self.Environment = None
        self.VpcConfig = None
        self.Version = "$LATEST"


class _Functions:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error
        self.calls: list[tuple[str, dict]] = []

    def get(self, name: str, **kwargs):
        self.calls.append((name, kwargs))
        if self._error is not None:
            raise self._error
        return self._response


class _Alias:
    FunctionVersion = "3"


class _Aliases:
    def get(self, function_name: str, alias: str) -> _Alias:
        return _Alias()


def _gateway(
    functions: _Functions, *, aliases: _Aliases | None = None
) -> BotocraftGateway:
    gateway = BotocraftGateway.__new__(BotocraftGateway)
    gateway._fns = functions
    if aliases is not None:
        gateway._aliases = aliases
    return gateway


def _not_found() -> ClientError:
    return ClientError(
        {"Error": {"Code": "ResourceNotFoundException", "Message": "missing"}},
        "GetFunction",
    )


def test_get_live_configuration_reads_configuration_not_the_body():
    configuration = _Configuration(memory=2048)
    body = _Body(configuration)
    assert not hasattr(body, "MemorySize")
    functions = _Functions(response=body)
    live = _gateway(functions).get_live_configuration("fn")
    assert functions.calls == [("fn", {})]
    assert live.memory == 2048


def test_get_environment_uses_configuration_of_the_qualified_get():
    configuration = _Configuration(environment=_Environment({"TOKEN": "ssm:/app:2"}))
    functions = _Functions(response=_Body(configuration))
    found = _gateway(functions, aliases=_Aliases()).get_environment("fn", "live")
    assert functions.calls == [("fn", {"Qualifier": "3"})]
    assert found == {"TOKEN": "ssm:/app:2"}


def test_function_exists_is_false_when_get_returns_none():
    assert _gateway(_Functions(response=None)).function_exists("fn") is False
    assert _gateway(_Functions(error=_not_found())).function_exists("fn") is False
    present = _Functions(response=_Body(_Configuration()))
    assert _gateway(present).function_exists("fn") is True
