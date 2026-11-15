"""The environment: the road grid, the traffic it carries and how it is measured.

The simulator advances in discrete steps of 1 s. It is not an agent, and the
agents never hold it: they reach it only through the views in
:mod:`traffic.mas.views`. Signal failures and their fallback plan
(:mod:`traffic.sim.failures`) are part of the environment too.
"""
