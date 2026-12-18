"""Control Tower: one long-context reviewer that watches a team of coding agents.

Savant reads the whole repository, every agent's full transcript and every diff
in a single request, finds conflicts *between* agents' work, and stops them
before they merge. Snap decides when a full review is worth running.
"""

__version__ = "0.1.0"
