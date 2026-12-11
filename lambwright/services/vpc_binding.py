"""The one comparison of a Function's ``vpc:`` block with its live binding."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lambwright.models.vpc import VpcBindingChange

if TYPE_CHECKING:
    from lambwright.models.vpc import VpcSpec
    from lambwright.services.gateway import LiveConfiguration


class VpcBindingClassifier:
    """
    Compare a Function's ``vpc:`` block with the binding it has now.

    Release uses it to decide whether to send ``VpcConfig`` and what to say; Plan
    uses ``field_changes`` to show what differs.  IDs compare as sets: the same IDs
    in another order are no change.  A Function is bound when it has any subnet.
    """

    #: The binding fields, in the order they are reported.
    FIELDS = ("subnets", "security_groups")

    def field_changes(
        self, vpc: VpcSpec | None, live: LiveConfiguration
    ) -> list[tuple[str, list[str], list[str]]]:
        """
        List the binding fields whose IDs differ from the live ones.

        Args:
            vpc: The resolved ``vpc:`` block, or ``None`` when there is none.
            live: What ``$LATEST`` is configured with now.

        Returns:
            One ``(field, live IDs, wanted IDs)`` per differing field, each list
            sorted; the wanted IDs are empty when there is no block.

        """
        changes = []
        for name in self.FIELDS:
            current = sorted(getattr(live, name))
            wanted = sorted(getattr(vpc, name)) if vpc is not None else []
            if current != wanted:
                changes.append((name, current, wanted))
        return changes

    def classify(
        self, vpc: VpcSpec | None, live: LiveConfiguration
    ) -> VpcBindingChange:
        """
        Decide whether Release sends the binding and what it calls the change.

        A Function with a block always has it sent, so a resend is idempotent.  A
        Function with no block receives ``VpcConfig`` only to be unbound.

        Args:
            vpc: The resolved ``vpc:`` block, or ``None`` when there is none.
            live: What ``$LATEST`` is configured with now.

        Returns:
            The kind of change (empty when unchanged) and whether to send it.

        """
        bound = bool(live.subnets)
        if vpc is None:
            if bound:
                return VpcBindingChange(kind="unbinding", send=True)
            return VpcBindingChange(kind="", send=False)
        if not bound:
            return VpcBindingChange(kind="binding", send=True)
        if self.field_changes(vpc, live):
            return VpcBindingChange(kind="rebinding", send=True)
        return VpcBindingChange(kind="", send=True)
