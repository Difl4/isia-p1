// City incident manager: a BDI agent written in AgentSpeak(L).
//
// It sits above the intersection controllers, at the level of the whole map,
// and never touches a signal or a unit. It reasons about the incidents the
// controllers have confirmed and asks them, through FIPA interactions, to do
// something about their contracts. Each controller decides whether to do it.
//
// Beliefs that arrive from outside (traffic/agents/incident_manager.py turns the
// messages into them):
//   incident(I, Link, Node)       a controller confirmed incident I on Link
//   stage(I, S)                   bidding, awarded or waiting
//   assigned(I, Unit, ArriveAt)   the unit on its way to I, and when it arrives
//   sources(I, N), source_of(I, S), persistent(I)   how I was confirmed
//   outcome(I, Real)              I is over; Real is true, false, or unknown when
//                                 nobody reported what the unit found
//   observed(I, T, Queue, MinQueue, Occupancy, Capacity)   answer to .observe
//   hotspot(Node, Link)           Link, an exit of Node, is nearly full
//   ahead(Vehicle, Link)          an emergency vehicle still has Link ahead
//   done(I, Action), refused(I, Action)   answers to .intervene
//
// Actions written in Python:
//   .observe(I)                       FIPA-Query to the controller of I
//   .intervene(I, Action, Hold, Why)  FIPA-Request to the controller of I
//   .note(Kind, What, I, Detail)      records a step of the reasoning in the log
//   .now(T)                           current simulated second
//
// Desires (the standing goals that the plans below serve):
//   D1 minimise disruption: the scarce units go first where a blockage is most
//      likely real, and are not spent on false alarms;
//   D2 keep emergency access: an incident on the way of an emergency vehicle
//      comes before the others;
//   D3 restore normal flow: close an incident as soon as its link flows again,
//      even if the unit's report was lost; once an incident is over, take up
//      again what was put on hold for it, and drop what no longer serves.

// ---- Initial beliefs -------------------------------------------------------

default_reliability(0.7).
margin(0.3).                 // how much more an incident must be worth to take its unit
release_hold(120).           // seconds the released incident waits before calling again
observe_every(30000).        // milliseconds of simulated time between observations
max_observations(10).
check_after(60).             // seconds after the unit's arrival before checking the link
max_checks(12).

// ---- Rules: what the agent concludes from what it believes -----------------

reliability_of(S, R) :- reliability(S, R).
reliability_of(S, R) :- not reliability(S, _) & default_reliability(R).

// Evidence about an incident. A blockage at the end of a link keeps vehicles at
// the stop line, so the smallest queue of the last minute never falls to zero;
// on a link that only looked stalled, the queue empties at each green.
independent(I) :- sources(I, N) & N >= 2.
blocking(I) :- observed(I, _, _, Min, _, _) & Min >= 3.
refuted(I) :- flowing(I, K) & K >= 2.

credibility(I, 1.0) :- blocking(I).
credibility(I, 0.1) :- not blocking(I) & refuted(I).
credibility(I, 0.9) :- not blocking(I) & not refuted(I) & independent(I).
credibility(I, C) :- not blocking(I) & not refuted(I) & not independent(I)
                     & source_of(I, S) & reliability_of(S, R) & C = R * 0.5.

credible(I) :- credibility(I, C) & C >= 0.5.
doubtful(I) :- incident(I, _, _) & not credible(I).

// Impact of an incident, for D1 and D2.
urgent(I) :- incident(I, L, _) & ahead(_, L).
disruptive(I) :- incident(I, L, _) & hotspot(_, L).
impact(I, 3) :- urgent(I).
impact(I, 2) :- not urgent(I) & disruptive(I).
impact(I, 1) :- not urgent(I) & not disruptive(I).

// What clearing an incident is worth. The agent compares this for the two
// courses of action open to it: leave a unit where it is going, or send it to
// another incident first.
value(I, V) :- credibility(I, C) & impact(I, M) & V = C * M.
worth_more(B, A) :- value(B, VB) & value(A, VA) & margin(D) & VB > VA + D.

// Whether a unit is still far from its incident: releasing it then costs little.
far(ArriveAt) :- .now(T) & ArriveAt > T + 10.

// ---- Plans -----------------------------------------------------------------

// A new incident: believe it, and question it if the evidence is weak (D1).
+incident(I, L, _) <- .note(believe, incident, I, L); !assess(I).

+!assess(I) : doubtful(I) <- .note(adopt, observe, I, none); +asked(I, 0); !observe(I).
+!assess(I) <- true.

// Ask for observations every 30 s while the incident lasts and the evidence
// has not settled it. The intention ends by itself when its context fails.
+!observe(I) : incident(I, _, _) & not blocking(I) & asked(I, K) & max_observations(M) & K < M
    <- .observe(I); -asked(I, K); K1 = K + 1; +asked(I, K1);
       observe_every(W); .wait(W); !observe(I).
+!observe(I) : incident(I, _, _) & blocking(I) <- .note(drop, observe, I, blocking).
+!observe(I) <- true.

// What the observations say.
+observed(I, _, _, Min, _, _) : Min < 1 & flowing(I, K)
    <- -flowing(I, K); K1 = K + 1; +flowing(I, K1).
+observed(I, _, _, Min, _, _) : Min < 1 <- +flowing(I, 1).
+observed(I, _, _, Min, _, _) : Min >= 3 & held(I)
    <- .note(revise, hold, I, blocking); .abolish(flowing(I, _)); -held(I); !resume(I).
+observed(I, _, _, Min, _, _) : Min >= 3
    <- .note(believe, blocking, I, Min); .abolish(flowing(I, _)).
+observed(_, _, _, _, _, _) <- true.

// D1 and D3: the evidence refutes an incident. The closure of its link, which
// sends the traffic round it, and the trip of its unit no longer serve: ask the
// controller to close it as a false alarm. The controller agrees only if its
// own readings show the queue emptying.
+flowing(I, K) : K >= 2 & incident(I, _, _) & not withdrawing(I) & not releasing(I, _)
    <- .note(adopt, withdraw, I, K); +withdrawing(I);
       .intervene(I, dismiss, 0, "the queue keeps emptying").
+flowing(_, _) <- true.

// D3: a unit should have reached the incident a minute ago. If its report is
// lost, the controller keeps the link closed long after it is clear. Check the
// link every 30 s until the incident is over; two observations of the queue
// emptying close it, as above.
+assigned(I, _, ArriveAt) : not watching(I)
    <- +watching(I); !watch(I, ArriveAt).
+assigned(_, _, _) <- true.

+!watch(I, ArriveAt) : check_after(D) & .now(T) & ArriveAt + D > T
    <- W = (ArriveAt + D - T) * 1000; .wait(W); +checked(I, 0); !check(I).
+!watch(I, _) <- +checked(I, 0); !check(I).

+!check(I) : incident(I, _, _) & checked(I, K) & max_checks(M) & K < M
    <- .observe(I); -checked(I, K); K1 = K + 1; +checked(I, K1);
       observe_every(W); .wait(W); !check(I).
+!check(_) <- true.

// D1 and D2: an incident waits for a unit that is on its way to one worth less.
// Deliberate: compare the two incidents, and commit to sending the unit to the
// one worth more.
+stage(B, waiting) : not held(B) & not releasing(_, _) & not releasing(B, _)
                     & assigned(A, U, ArriveAt) & far(ArriveAt) & worth_more(B, A)
    <- !reallocate(U, A, B).
+stage(B, awarded) : releasing(A, B)
    <- .note(revise, reallocate, A, B); -releasing(A, B); +obsolete(A).
+stage(B, awarded) : held(B) <- -held(B).
+stage(_, _) <- true.

+!reallocate(U, A, B)
    <- .note(adopt, reallocate, A, B); +releasing(A, B);
       release_hold(H); .intervene(A, release, H, "the unit is needed elsewhere first").

// The controller released the unit: carry the intention on, or, if it no
// longer serves, undo it.
+done(A, release) : releasing(A, B)
    <- -done(A, release); -releasing(A, B); +held(A); !resume(B).
+done(A, release) : obsolete(A)
    <- -done(A, release); -obsolete(A); .note(drop, reallocate, A, obsolete); !resume(A).
+done(A, release)
    <- -done(A, release); .note(drop, reallocate, A, obsolete); !resume(A).
+done(I, call_now) <- -done(I, call_now).
+done(I, dismiss) <- -done(I, dismiss); -withdrawing(I).

+refused(A, release) : releasing(A, B)
    <- -refused(A, release); -releasing(A, B); .note(drop, reallocate, A, refused).
+refused(A, release) : obsolete(A) <- -refused(A, release); -obsolete(A).
+refused(A, release) <- -refused(A, release).
+refused(I, call_now) <- -refused(I, call_now).
+refused(I, dismiss)
    <- -refused(I, dismiss); -withdrawing(I); .abolish(flowing(I, _));
       .note(drop, withdraw, I, refused).

+!resume(B) : stage(B, waiting) <- .intervene(B, call_now, 0, "a unit is free for it").
+!resume(B) <- .note(drop, resume, B, not_waiting).

// D3: an incident is over. Learn from it, forget it, and take up what was put
// on hold.
+outcome(I, Real)
    <- .note(believe, outcome, I, Real); .findall(S, source_of(I, S), Sources);
       !rate(Sources, Real); !tidy(I); !resume_held.

+!rate(_, unknown) <- true.
+!rate([], _) <- true.
+!rate([S | Rest], true) : reliability_of(S, R)
    <- R1 = R + 0.3 * (1 - R); !set_reliability(S, R1); !rate(Rest, true).
+!rate([S | Rest], false) : reliability_of(S, R)
    <- R1 = R * 0.5; !set_reliability(S, R1); !rate(Rest, false).

+!set_reliability(S, R) : reliability(S, Old) <- -reliability(S, Old); +reliability(S, R).
+!set_reliability(S, R) <- +reliability(S, R).

+!tidy(I)
    <- .abolish(incident(I, _, _)); .abolish(stage(I, _)); .abolish(assigned(I, _, _));
       .abolish(sources(I, _)); .abolish(source_of(I, _)); .abolish(persistent(I));
       .abolish(observed(I, _, _, _, _, _)); .abolish(flowing(I, _)); .abolish(asked(I, _));
       .abolish(held(I)); .abolish(withdrawing(I)); .abolish(obsolete(I));
       .abolish(watching(I)); .abolish(checked(I, _));
       .abolish(releasing(I, _)); .abolish(releasing(_, I)); .abolish(outcome(I, _)).

+!resume_held : held(A) & credible(A) & stage(A, waiting)
    <- -held(A); .note(adopt, resume, A, held); !resume(A).
+!resume_held <- true.
