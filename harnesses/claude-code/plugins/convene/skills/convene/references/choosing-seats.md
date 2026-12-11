# Choosing seats

A seat is persona × harness × model × tools. Choose each on purpose.
`convene personas` prints every persona id with what it reviews, and
`convene doctor --no-probes` prints the harnesses installed here; take
both from the commands rather than from memory.

**Persona.** `convene personas list` prints the catalog. The starter set
covers a skeptic (`quinn-t-shun`), an adversary (`ada-versary`), a
maintainer (`connie-tinuity`), a measurer (`emma-pirical`), a threat
modeler (`sec-urity`), a reader of the outside (`axel-cess`), an
architect (`archie-tecture`), a tester (`tess-tcase`), a domain expert
(`xavier-pert`, who takes the domain from the brief) and a performance
reviewer (`percy-formance`). A
project can add its own under `.convene/personas/`; a project persona
shadows a plugin one with the same id. Three seats with three
perspectives beat five seats with one.

**Harness and model.** Independence is the point. When you are Claude,
put at least one seat on Codex when it is installed, and prefer a model
that is not the one you are running on. Every seat's served model is
verified from the harness's own evidence and stamped on its receipt; a
mismatch fails the seat rather than passing quietly. Name a model by
its family unless the user asked for a version: `fable`, `opus`, `sonnet`,
`haiku`, `terra`, `sol`, `neon`, `carbon`, `hydrogen`.
The engine resolves a family to the newest
version that harness lists, so a plan never goes stale when a model ships.
A version such as `opus-5.5` or `gpt-5.6-terra` pins the seat to it. A
name the catalog cannot place is refused, and the refusal lists the
families it has.

**A judge.** A fanout's judge sees only the lettered attempts. Put it on
a model family that made none of them where you can: a model tends to
rate its own family's writing higher, so a Claude judge may favor the
Claude attempt for its style rather than its substance. A persona that
distrusts claims (`quinn-t-shun`) suits the role. On any tier but
`enforced`, its receipt says `judging is advisory`.

**Tools.** `read` (the default) lets a seat read the repository and its
materials. `none` is for a seat that must answer from the brief alone;
it cannot take materials. `write` adds edit and shell tools, which a
panel does not need. Every seat can search and fetch from the web unless
`web = false` closes it; close it when a seat's view must rest on the
brief and the repository alone, and expect the board to mark that seat
`[no web]`. `images = true` opens image generation on agy and Codex.

**Isolation.** Every seat runs under the strongest tier the machine has
(`enforced` on Linux with bubblewrap, else `private-home`), and its
receipt names it, unless it is trusted. `trusted = true` runs a seat on
the host as the user, under tier `none`: their own home, logins and
files, as their own subagent would. Choose it when the work needs the
user's world more than an independent view of it, such as files spread
across the machine or a real directory to write in (`dirs`). Keep seats
jailed when independence or containment is the point: a review whose
verdict must not lean on the caller's setup, and every fanout, which
refuses trusted seats. When a jailed seat fails but its CLI works by
hand, run `convene doctor --live HARNESS`.

**Cost.** Up to two seats of one harness run at once (`per_harness`),
and harnesses run side by side. When the brief is new, set `jobs = 1`
and put a cheap seat first: a broken assignment is found by whichever
seat runs first, and that seat should be the one it costs least to
throw away.
