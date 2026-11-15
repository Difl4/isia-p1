"""What the agents run on: the shared clock, the simulated network and messages.

:mod:`traffic.mas.lockstep` runs the SPADE agents on the simulator's clock,
:mod:`traffic.mas.netsim` delivers their messages with the scenario's latency
and losses, :mod:`traffic.mas.messages` defines the FIPA-ACL schemas,
:mod:`traffic.mas.views` limits what each agent sees of the world and
:mod:`traffic.mas.runtime` starts SPADE and reports failures.
"""
