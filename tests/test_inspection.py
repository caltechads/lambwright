"""Snapshots of Functions for ``show``: versions, the live Alias, and the Live move."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from lambwright.models.config import FunctionSpec
from lambwright.models.inspection import (
    FunctionSnapshot,
    SecretRead,
    VersionFact,
    VersionListing,
    VersionView,
)
from lambwright.services.gateway import (
    AliasState,
    BotocraftGateway,
    BotocraftParameterGateway,
)
from lambwright.services.inspection import InspectionService, initial_version
from lambwright.services.live_move import ACTOR_KEY, LIVE_KEY, format_live_value


def _arn(function_name: str) -> str:
    """Return the unqualified Function ARN for ``function_name``."""
    return f"arn:aws:lambda:us-west-2:123456789012:function:{function_name}"


#: The Function ARN the listing hands to ``list_tags``.
ARN = _arn("p-h-test")

#: A qualified Alias ARN, distinct from ``ARN``, so a test can see which was sent.
ALIAS_ARN = f"{ARN}:live"

#: The caller recorded on a Live move.
ACTOR = "arn:aws:iam::123456789012:user/ada"

#: The moment a Live-move tag names.
AT = datetime(2026, 12, 15, 23, 1, tzinfo=timezone.utc)

SPEC = FunctionSpec(
    name="h",
    function_name="p-h-test",
    image="r/p:1",
    command=["h"],
    description="d",
    memory=128,
    timeout=3,
    ephemeral_storage=512,
    environment={},
)


def _spec(name: str, function_name: str) -> FunctionSpec:
    """Return a Function spec with the fields a snapshot reads."""
    return FunctionSpec(
        name=name,
        function_name=function_name,
        image="r/p:1",
        command=["h"],
        description="d",
        memory=128,
        timeout=3,
        ephemeral_storage=512,
        environment={},
    )


def _listing(*numbers: str, arn: str = ARN) -> VersionListing:
    """Return published versions in ascending order, so the service must sort."""
    start = datetime(2026, 12, 14, 23, 1, tzinfo=timezone.utc)
    facts = tuple(
        VersionFact(number, start.replace(day=14 + index))
        for index, number in enumerate(numbers)
    )
    return VersionListing(versions=facts, function_arn=arn)


def _tags(version: str, *, actor: str | None = ACTOR) -> dict[str, str]:
    """Return Live-move tags naming ``version``."""
    tags = {LIVE_KEY: format_live_value(f"{ARN}:{version}", AT)}
    if actor is not None:
        tags[ACTOR_KEY] = actor
    return tags


@dataclass
class _Fn:
    """One Function's answers."""

    exists: bool = True
    alias: AliasState | None = field(
        default_factory=lambda: AliasState("3", arn=ALIAS_ARN)
    )
    alias_error: BaseException | None = None
    tags: dict[str, str] = field(default_factory=dict)
    tag_error: BaseException | None = None
    listing: VersionListing = field(default_factory=lambda: _listing("1", "2", "3"))


class _Gateway:
    """In-memory reads. Records every call a snapshot might skip."""

    def __init__(self, functions: dict[str, _Fn]) -> None:
        self._functions = functions
        self.exists_calls: list[str] = []
        self.version_calls: list[str] = []
        self.alias_calls: list[str] = []
        self.tag_calls: list[str] = []
        self.view_calls: list[tuple[str, str]] = []

    def function_exists(self, function_name: str) -> bool:
        self.exists_calls.append(function_name)
        return self._functions[function_name].exists

    def list_version_facts(self, function_name: str) -> VersionListing:
        self.version_calls.append(function_name)
        return self._functions[function_name].listing

    def get_alias(self, function_name: str, alias: str) -> AliasState:
        self.alias_calls.append(function_name)
        state = self._functions[function_name]
        if state.alias_error is not None:
            raise state.alias_error
        if state.alias is None:
            msg = f"alias {alias} does not exist on {function_name}"
            raise LookupError(msg)
        return state.alias

    def list_tags(self, function_arn: str) -> dict[str, str]:
        self.tag_calls.append(function_arn)
        state = self._functions[function_name_of(function_arn)]
        if state.tag_error is not None:
            raise state.tag_error
        return dict(state.tags)

    def get_version_view(self, function_name: str, number: str):
        self.view_calls.append((function_name, number))
        msg = "snapshot must not read a Version view"
        raise AssertionError(msg)


def function_name_of(function_arn: str) -> str:
    """Return the function name in an unqualified or qualified function ARN."""
    parts = function_arn.split(":")
    return parts[6]


def _run(gateway: _Gateway, *specs: FunctionSpec):
    """Snapshot ``specs`` and return the rows plus the progress names."""
    seen: list[str] = []
    rows = InspectionService(gateway).snapshot(specs, seen.append)
    return rows, seen


def _throttle() -> ClientError:
    """Return the tag error Lambda sends when the call is throttled."""
    return ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": "Rate exceeded"}},
        "ListTags",
    )


class _Item:
    """One row from ``versions()``."""

    def __init__(self, version: str, modified: str) -> None:
        self.Version = version
        self.LastModified = modified
        self.FunctionArn = f"{ARN}:{version}"


class _VersionFns:
    """``get`` for existence and ``versions`` for the listing."""

    def __init__(self, versions: list[_Item]) -> None:
        self._versions = versions
        self.gets: list[tuple[str, dict]] = []

    def get(self, name: str, **kwargs):
        self.gets.append((name, kwargs))
        return _Existing()

    def versions(self, name: str) -> list[_Item]:
        return self._versions


class _Existing:
    """A GetFunction body whose configuration is present."""

    def __init__(self) -> None:
        self.Configuration = object()


class _FoundAlias:
    """The live Alias, pointing at version 2."""

    FunctionVersion = "2"
    RoutingConfig = None
    RevisionId = "rev"
    AliasArn = ALIAS_ARN


class _Aliases:
    def get(self, function_name: str, alias: str) -> _FoundAlias:
        return _FoundAlias()


class _TagClient:
    def __init__(self) -> None:
        self.resources: list[str] = []

    def list_tags(self, **kwargs: str) -> dict:
        self.resources.append(kwargs["Resource"])
        return {"Tags": {}}


def test_versions_are_newest_first_with_published_time():
    """Published versions sort by number, and ``LastModified`` is an aware UTC time."""
    fns = _VersionFns(
        [
            _Item("1", "2026-12-14T23:01:00.000+0000"),
            _Item("$LATEST", "2026-12-17T23:01:00.000+0000"),
            _Item("2", "2026-12-15T23:01:00.000+0000"),
            _Item("10", "2026-12-16T23:01:00.000+0000"),
        ]
    )
    client = _TagClient()
    gateway = BotocraftGateway.__new__(BotocraftGateway)
    gateway._fns = fns
    gateway._aliases = _Aliases()
    gateway._lambda = client
    seen: list[str] = []
    [snap] = InspectionService(gateway).snapshot([SPEC], seen.append)
    assert [fact.number for fact in snap.versions] == ["10", "2", "1"]
    published = snap.versions[1].published
    assert published == datetime(2026, 12, 15, 23, 1, tzinfo=timezone.utc)
    assert published.tzinfo is timezone.utc
    assert snap.live_version == "2"
    assert initial_version(snap) == "2"
    assert snap.name == "h"
    assert snap.function_name == "p-h-test"
    assert seen == ["p-h-test"]
    assert fns.gets == [("p-h-test", {})]
    assert client.resources == [ARN]


def test_failed_function_keeps_its_row_and_advances_progress():
    """One Alias failure leaves that row and still advances past both Functions."""
    bad = "p-bad-test"
    good = "p-ok-test"
    gateway = _Gateway(
        {
            bad: _Fn(
                alias_error=RuntimeError("alias read failed"),
                listing=_listing("1", "2", arn=_arn(bad)),
            ),
            good: _Fn(
                alias=AliasState("5"),
                listing=_listing("5", "9", arn=_arn(good)),
            ),
        }
    )
    rows, seen = _run(gateway, _spec("bad", bad), _spec("ok", good))
    assert seen == [bad, good]
    assert [row.name for row in rows] == ["bad", "ok"]
    assert rows[0].function_name == bad
    assert rows[0].error == "alias read failed"
    assert [fact.number for fact in rows[0].versions] == ["2", "1"]
    assert rows[0].live_version is None
    assert rows[1].error is None
    assert rows[1].function_name == good
    assert rows[1].live_version == "5"
    assert [fact.number for fact in rows[1].versions] == ["9", "5"]
    assert rows[1].routing == {}


def test_missing_alias_still_lists_versions():
    """A missing Alias keeps the Versions and selects the newest number."""
    gateway = _Gateway({SPEC.function_name: _Fn(alias=None)})
    [snap], seen = _run(gateway, SPEC)
    assert [fact.number for fact in snap.versions] == ["3", "2", "1"]
    assert snap.live_version is None
    assert snap.routing == {}
    assert snap.error == "alias live does not exist on p-h-test"
    assert initial_version(snap) == "3"
    assert seen == ["p-h-test"]
    assert gateway.version_calls == ["p-h-test"]
    assert gateway.tag_calls == [ARN]


def test_missing_function_has_no_versions():
    """A Function Terraform has not created has no Versions and no further reads."""
    gateway = _Gateway({SPEC.function_name: _Fn(exists=False)})
    [snap], seen = _run(gateway, SPEC)
    assert snap.versions == ()
    assert snap.live_version is None
    assert snap.routing == {}
    assert snap.live_move is None
    assert snap.error == (
        "function p-h-test does not exist (has Terraform created it?)"
    )
    assert initial_version(snap) is None
    assert seen == ["p-h-test"]
    assert gateway.exists_calls == ["p-h-test"]
    assert gateway.version_calls == []
    assert gateway.alias_calls == []
    assert gateway.tag_calls == []
    assert gateway.view_calls == []


def test_version_view_is_cached():
    """The first read of a Version calls the gateway; reselecting it does not."""
    sentinel = "https://do-not-log.example/presign"
    functions = _ViewFns(_view_body(sentinel))
    gateway = BotocraftGateway.__new__(BotocraftGateway)
    gateway._fns = functions
    service = InspectionService(gateway)
    first = service.version("fn", "4")
    second = service.version("fn", "4")
    assert first is second
    assert functions.calls == [("fn", {"Qualifier": "4"})]
    assert (
        first.resolved_image_uri == "111.dkr.ecr.us-west-2.amazonaws.com/app@sha256:abc"
    )
    assert first.image_uri == "111.dkr.ecr.us-west-2.amazonaws.com/app:raw"
    assert first.description == "hello"
    assert first.command == ("app.handler",)
    assert first.memory == 512
    assert first.timeout == 15
    assert first.ephemeral_storage == 1024
    assert first.subnets == ("subnet-a",)
    assert first.security_groups == ("sg-a",)
    assert first.environment == {"MODE": "on"}
    assert first.error is None
    assert sentinel not in repr(first)


def test_live_move_hidden_unless_it_names_the_primary():
    """The Live move is kept only when its Version is the Alias primary."""
    hidden, hidden_gateway = _one(tags=_tags("2"))
    assert hidden.live_version == "3"
    assert hidden.live_move is None
    assert hidden.error is None
    assert hidden_gateway.tag_calls == [ARN]

    shown, _shown_gateway = _one(tags=_tags("3"))
    assert shown.live_move is not None
    assert shown.live_move.at == AT
    assert shown.live_move.actor == ACTOR
    assert shown.error is None

    no_actor, _no_actor_gateway = _one(tags=_tags("3", actor=None))
    assert no_actor.live_move is not None
    assert no_actor.live_move.actor is None
    assert no_actor.live_move.at == AT
    assert no_actor.error is None

    garbage, _garbage_gateway = _one(tags={LIVE_KEY: "not-a-move"})
    assert garbage.live_move is None
    assert garbage.error is None

    split, _split_gateway = _one(
        alias=AliasState("2", {"3": 0.4}, arn=ALIAS_ARN),
        tags=_tags("2"),
    )
    assert split.live_version == "2"
    assert split.routing == {"3": 0.4}
    assert split.live_move is not None
    assert split.live_move.at == AT
    assert split.error is None


def test_list_tags_access_denied_is_an_empty_record():
    """An empty tag map is an absent Live move, not an error."""
    gateway = _Gateway({SPEC.function_name: _Fn(tags={})})
    [snap], _seen = _run(gateway, SPEC)
    assert gateway.tag_calls == [ARN]
    assert snap.live_move is None
    assert snap.error is None
    assert [fact.number for fact in snap.versions] == ["3", "2", "1"]


def test_list_tags_other_error_keeps_the_versions():
    """A tag error other than access denied is on the row, and the Versions stay."""
    gateway = _Gateway(
        {
            SPEC.function_name: _Fn(
                tag_error=_throttle(), alias=AliasState("2", arn=ALIAS_ARN)
            )
        }
    )
    [snap], _seen = _run(gateway, SPEC)
    assert snap.error == "Rate exceeded"
    assert [fact.number for fact in snap.versions] == ["3", "2", "1"]
    assert snap.live_version == "2"
    assert snap.live_move is None


def _one(**changes):
    """Snapshot the default Function with ``changes`` applied to its answers."""
    gateway = _Gateway({SPEC.function_name: _Fn(**changes)})
    rows, _seen = _run(gateway, SPEC)
    return rows[0], gateway


class _ImageConfig:
    def __init__(self) -> None:
        self.Command = ["app.handler"]


class _ImageConfigResponse:
    def __init__(self) -> None:
        self.ImageConfig = _ImageConfig()


class _Storage:
    def __init__(self) -> None:
        self.Size = 1024


class _Vpc:
    def __init__(self) -> None:
        self.SubnetIds = ["subnet-a"]
        self.SecurityGroupIds = ["sg-a"]


class _Environment:
    def __init__(self) -> None:
        self.Variables = {"MODE": "on"}


class _Configuration:
    def __init__(self) -> None:
        self.Description = "hello"
        self.MemorySize = 512
        self.Timeout = 15
        self.EphemeralStorage = _Storage()
        self.ImageConfigResponse = _ImageConfigResponse()
        self.VpcConfig = _Vpc()
        self.Environment = _Environment()


class _Code:
    def __init__(self, location: str) -> None:
        self.ImageUri = "111.dkr.ecr.us-west-2.amazonaws.com/app:raw"
        self.ResolvedImageUri = "111.dkr.ecr.us-west-2.amazonaws.com/app@sha256:abc"
        self.Location = location


class _ViewBody:
    def __init__(self, location: str) -> None:
        self.Configuration = _Configuration()
        self.Code = _Code(location)


class _ViewFns:
    def __init__(self, body: _ViewBody) -> None:
        self._body = body
        self.calls: list[tuple[str, dict]] = []

    def get(self, name: str, **kwargs):
        self.calls.append((name, kwargs))
        return self._body


def _view_body(location: str) -> _ViewBody:
    """Return a GetFunction body with configuration, both image URIs, and a URL."""
    return _ViewBody(location)


#: The Function row ``reveal`` is asked about. The Secret values are on the Version.
REVEAL_ROW = FunctionSnapshot(name=SPEC.name, function_name=SPEC.function_name)

#: The published Version whose cached environment ``reveal`` reads.
FUNCTION_VERSION = "4"

#: A Parameter path pinned as version 3.
TOKEN = "/p/test/token"

#: A second Parameter, so one failure can leave another key revealed.
OTHER = "/p/test/other"

#: The decrypted value of ``TOKEN`` at version 3.
PINNED_PLAINTEXT = "pinned-v3"

#: The decrypted value of ``OTHER``.
OTHER_PLAINTEXT = "other-plain"

#: An AccessDenied message. ``reveal`` must return it unchanged.
DENIED = "User is not authorized to perform: ssm:GetParameters"


def _refuse_collapsed_read(*_args, **_kwargs):
    """Fail when reveal goes through the reads that drop ``InvalidParameters``."""
    msg = "reveal reads get_parameters, not get, get_version, or get_many"
    raise AssertionError(msg)


def _reveal_parameters() -> BotocraftParameterGateway:
    """Return a parameter gateway whose collapsed reads cannot satisfy reveal."""
    session = boto3.Session(
        aws_access_key_id="x",
        aws_secret_access_key="x",
        region_name="us-west-2",
    )
    from botocraft.services.ssm import Parameter

    gateway = BotocraftParameterGateway.__new__(BotocraftParameterGateway)
    gateway._params = Parameter.objects.using(session)
    gateway._params.get_many = _refuse_collapsed_read
    gateway.get = _refuse_collapsed_read  # type: ignore[method-assign]
    gateway.get_version = _refuse_collapsed_read  # type: ignore[method-assign]
    gateway._read = _refuse_collapsed_read  # type: ignore[method-assign]
    return gateway


class _RevealViews:
    """``get_version_view`` for one cached environment. Counts every read."""

    def __init__(self, environment: dict[str, str]) -> None:
        self.calls: list[tuple[str, str]] = []
        self._environment = environment

    def get_version_view(self, function_name: str, number: str) -> VersionView:
        self.calls.append((function_name, number))
        return VersionView(environment=dict(self._environment))


def _cached_reveal(environment: dict[str, str]):
    """Return a service whose Version cache already holds ``environment``."""
    views = _RevealViews(environment)
    parameters = _reveal_parameters()
    service = InspectionService(views, parameters)
    service.version(SPEC.function_name, FUNCTION_VERSION)
    return service, views, parameters


def _found(name: str, value: str, version: int) -> dict:
    """Return a ``get_parameters`` body that holds one decrypted Parameter."""
    return {
        "Parameters": [
            {"Name": name, "Type": "SecureString", "Value": value, "Version": version}
        ]
    }


def _invalid(selector: str) -> dict:
    """Return a 200 whose ``InvalidParameters`` names ``selector``."""
    return {"Parameters": [], "InvalidParameters": [selector]}


def _expected(selector: str) -> dict:
    """Return the ``get_parameters`` request for one selector."""
    return {"Names": [selector], "WithDecryption": True}


def test_reveal_pinned_version_returns_its_plaintext():
    """A pin ``ssm:/path:3`` is the decrypted value of that Parameter version."""
    service, views, parameters = _cached_reveal(
        {"TOKEN": f"ssm:{TOKEN}:3", "MODE": "on"}
    )
    with Stubber(parameters._params.client) as stub:
        stub.add_response(
            "get_parameters",
            _found(TOKEN, PINNED_PLAINTEXT, 3),
            _expected(f"{TOKEN}:3"),
        )
        revealed = service.reveal(REVEAL_ROW, SPEC.function_name, FUNCTION_VERSION)
        stub.assert_no_pending_responses()
    assert revealed == {"TOKEN": SecretRead(PINNED_PLAINTEXT, False)}
    assert views.calls == [(SPEC.function_name, FUNCTION_VERSION)]


def test_reveal_missing_version_names_that_version():
    """A 200 that lists the pin in ``InvalidParameters`` names the missing version."""
    service, _views, parameters = _cached_reveal({"TOKEN": f"ssm:{TOKEN}:3"})
    with Stubber(parameters._params.client) as stub:
        stub.add_response(
            "get_parameters",
            _invalid(f"{TOKEN}:3"),
            _expected(f"{TOKEN}:3"),
        )
        revealed = service.reveal(REVEAL_ROW, SPEC.function_name, FUNCTION_VERSION)
        stub.assert_no_pending_responses()
    assert revealed == {
        "TOKEN": SecretRead("Parameter version 3 does not exist.", True)
    }


def test_reveal_missing_path_says_the_parameter_does_not_exist():
    """An unpinned path listed in ``InvalidParameters`` says it does not exist."""
    service, _views, parameters = _cached_reveal({"TOKEN": f"ssm:{TOKEN}"})
    with Stubber(parameters._params.client) as stub:
        stub.add_response(
            "get_parameters",
            _invalid(TOKEN),
            _expected(TOKEN),
        )
        revealed = service.reveal(REVEAL_ROW, SPEC.function_name, FUNCTION_VERSION)
        stub.assert_no_pending_responses()
    assert revealed == {"TOKEN": SecretRead("Parameter does not exist.", True)}


def test_reveal_parameter_not_found_says_the_parameter_does_not_exist():
    """``ParameterNotFound`` is ``Parameter does not exist.`` for a pin too."""
    service, _views, parameters = _cached_reveal({"TOKEN": f"ssm:{TOKEN}:3"})
    with Stubber(parameters._params.client) as stub:
        stub.add_client_error(
            "get_parameters",
            service_error_code="ParameterNotFound",
            service_message="Parameter /p/test/token not found.",
            expected_params=_expected(f"{TOKEN}:3"),
        )
        revealed = service.reveal(REVEAL_ROW, SPEC.function_name, FUNCTION_VERSION)
        stub.assert_no_pending_responses()
    assert revealed == {"TOKEN": SecretRead("Parameter does not exist.", True)}


def test_reveal_access_denied_keeps_the_message():
    """An AccessDenied error is that error's message, unchanged."""
    service, _views, parameters = _cached_reveal({"TOKEN": f"ssm:{TOKEN}:3"})
    with Stubber(parameters._params.client) as stub:
        stub.add_client_error(
            "get_parameters",
            service_error_code="AccessDeniedException",
            service_message=DENIED,
            expected_params=_expected(f"{TOKEN}:3"),
        )
        revealed = service.reveal(REVEAL_ROW, SPEC.function_name, FUNCTION_VERSION)
        stub.assert_no_pending_responses()
    assert revealed == {"TOKEN": SecretRead(DENIED, True)}


def test_reveal_one_failure_still_returns_the_other_secret():
    """One pin's failure leaves the other secret's plaintext in the result."""
    service, _views, parameters = _cached_reveal(
        {
            "TOKEN": f"ssm:{TOKEN}:3",
            "MODE": "on",
            "OTHER": f"ssm:{OTHER}:1",
        }
    )
    with Stubber(parameters._params.client) as stub:
        stub.add_client_error(
            "get_parameters",
            service_error_code="AccessDeniedException",
            service_message=DENIED,
            expected_params=_expected(f"{TOKEN}:3"),
        )
        stub.add_response(
            "get_parameters",
            _found(OTHER, OTHER_PLAINTEXT, 1),
            _expected(f"{OTHER}:1"),
        )
        revealed = service.reveal(REVEAL_ROW, SPEC.function_name, FUNCTION_VERSION)
        stub.assert_no_pending_responses()
    assert revealed == {
        "TOKEN": SecretRead(DENIED, True),
        "OTHER": SecretRead(OTHER_PLAINTEXT, False),
    }


def test_reveal_without_a_parameter_gateway_says_so():
    """``reveal`` does not call SSM itself when no parameter gateway was given."""
    views = _RevealViews({"TOKEN": f"ssm:{TOKEN}:3"})
    service = InspectionService(views)
    service.version(SPEC.function_name, FUNCTION_VERSION)
    with pytest.raises(RuntimeError, match="parameter gateway"):
        service.reveal(REVEAL_ROW, SPEC.function_name, FUNCTION_VERSION)
    assert views.calls == [(SPEC.function_name, FUNCTION_VERSION)]


def test_reveal_does_not_fetch_an_uncached_version():
    """A cold cache is an error, not another ``GetFunction``."""
    views = _RevealViews({"TOKEN": f"ssm:{TOKEN}:3"})
    service = InspectionService(views, _reveal_parameters())
    with pytest.raises(LookupError, match="has not been read"):
        service.reveal(REVEAL_ROW, SPEC.function_name, FUNCTION_VERSION)
    assert views.calls == []
