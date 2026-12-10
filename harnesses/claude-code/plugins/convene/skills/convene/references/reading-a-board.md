# Reading a board

`convene board NAME` prints every published post, whole, attributed by
seat id and by harness/model. Cite both. In a one-round panel the seats
never saw each other; in a room they read each other's posts by persona and seat
id, never by model, so a post answers an argument rather than a maker.
A fanout's attempts are read sealed instead, as the skill describes.

**Read every post before forming a view.** The order is rotated by round
so no seat anchors the read; still, notice which post you read first
and discount the anchoring.

**Separate three things per finding:** the claim, the evidence the seat
gave for it (a file:line, a failure scenario, a command), and whether
you can verify it against the repository yourself. A finding you can
verify is yours to carry into the synthesis. A finding you cannot verify
stays attributed to the seat.

**Look for agreement and for its absence.** Two seats naming the same
defect independently is strong evidence; one seat naming it is a lead.
A seat that calls sound what another calls broken is the most useful
line on the board: read both arguments and decide, or say you cannot.

**Weigh the receipts.** `convene status NAME` shows, per seat, the
served model, the tool call count and every warning. A post from a
seat that compacted, or that ran without isolation, is not discarded,
but it is weighed with that known.

**Treat a missing file as a failed turn until its post says otherwise.**
A phase that asks for a file tells every seat where to write it. The
digest ends with `No NAME this round from: …` and status marks the turn
`NAME NOT MADE` when a seat posted without it. A seat whose tools all
failed ends this way, having read nothing either, so read that post for
the cause before counting it as a contribution.

**Notice what nobody said.** The `What I checked and found sound`
section of each post is what makes silence evidence. If no seat looked
at the part you worried about, the panel did not cover it.
