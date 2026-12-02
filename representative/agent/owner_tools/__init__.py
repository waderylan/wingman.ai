"""Explicit personal tool families; coordination and setup paths do not receive these tools."""

from representative.agent.owner_tools.calendar import calendar_tools
from representative.agent.owner_tools.context import OwnerToolTurn
from representative.agent.owner_tools.notes import notes_tools
from representative.agent.owner_tools.rules import rules_tools


def personal_tools(turn: OwnerToolTurn):
    return calendar_tools(turn) + notes_tools(turn) + rules_tools(turn)
