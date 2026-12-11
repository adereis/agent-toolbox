# Writing a brief

A brief is what every seat reads before anything else. It sets the task;
it must not set the answer.

**Say what the change is for.** One paragraph: the problem, the
approach the author chose, what a maintainer would want to be true
before merging. The panel preset already tells seats where the diff and
the commit log are, so do not restate the range.

**Say what a good post looks like.** The instrument (`review` by
default) already asks for numbered findings with severity, location and
a failure scenario. Add what is specific to this change: the invariant
that matters most, the platform it must run on, the user it must not
break.

**Do not say what to find.** "Check the error handling in `save()`"
turns three independent reviewers into one reviewer with three
sessions. If you already suspect a defect, keep it for the synthesis
and see whether the seats find it unprompted; that is evidence.

**Do not state a verdict.** A seat told "we think this is fine" or
"this is probably wrong" weighs the change by your view rather than by
what it does. Who or which model made the change is not a verdict: a
panel's materials carry the commit log with its authors and trailers,
and a review is read attributed anyway. Material filenames are shown to
seats; give a file a `label` when its name carries a verdict.

**Check the ignore rules before seats write code.** A clone seat's
patch carries every new file git does not ignore, because a seat that
creates a source file seldom stages it. Build output rides along the same
way: a fanout over a Python project with no `__pycache__/` in its
`.gitignore` hands every attempt that ran its tests a patch full of
bytecode, and the judge marks it down for that. Seats are told to delete
what they do not mean to submit, and the cheaper ones do not always
listen; fix the ignore rules in the project instead.

**Name only what the seat can see.** A seat sees the repository (when
its scope is `repo`), its own clone (`clone`) and its
`materials/`. A file elsewhere on this machine, such as a diff in
`~/tmp` or a render in a scratchpad, goes in the plan's `materials` by
its absolute or `~/` path and is named in the brief as `materials/NAME`;
a folder of screenshots is one entry, named as `materials/FOLDER/...`. `prepare` refuses a brief
naming a host path a jailed seat cannot see, and `run` refuses such a
chair note, before any model is called. A trusted seat runs on the
host and opens any path the brief names, so its brief may point at files
where they are. In a clone, name repository files by their path relative
to the repository root.

**Keep it short.** Everything the seat needs is in the materials. A
brief longer than a screen is usually a review in disguise.
