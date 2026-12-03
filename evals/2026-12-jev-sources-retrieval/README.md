# Jev Sources retrieval eval, December 2026

Part of [Evals](../), the list of every eval in this repo.

This folder holds the source of this eval's page. GitHub shows an HTML file as code, so the images below are screenshots of the live page: **[the Jev Sources retrieval eval](https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/)**.

The page reports how [Jev Sources](../../jev-sources/) was tested: its four latest changes against the skill without them, on 109 held-out requests. It also covers how the answer key was checked and what the test leaves out.

Each image is one part of the [live page](https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/).

### 1. Executive summary

The result in one table: fact recall rose from 0.712 to 0.814, and every guardrail held.

<a href="https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/#summary"><picture><source media="(prefers-color-scheme: dark)" srcset="images/summary-dark.png"><img alt="Executive summary" src="images/summary-light.png"></picture></a>

### 2. Methodology

How the test was set up: the same requests through both versions, a design frozen before held-out scoring, and the rule for shipping.

<a href="https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/#methodology"><picture><source media="(prefers-color-scheme: dark)" srcset="images/methodology-dark.png"><img alt="Methodology" src="images/methodology-light.png"></picture></a>

### 3. What was tested

The four steps the changes touch, and the hook rule that decides when the assistant is sent to the skill.

<a href="https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/#tested"><picture><source media="(prefers-color-scheme: dark)" srcset="images/tested-dark.png"><img alt="What was tested" src="images/tested-light.png"></picture></a>

### 4. Development set testing

Every change tried on the development set, and which were kept. The four kept changes together became the treatment, tested once on the held-out set.

<a href="https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/#tested"><picture><source media="(prefers-color-scheme: dark)" srcset="images/devset-dark.png"><img alt="Development set testing" src="images/devset-light.png"></picture></a>

### 5. Primary metric and guardrail

Each bar is a difference with its 97.5% interval. Both fact recall bars sit right of 0; section precision falls but stays inside its margin.

<a href="https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/#primary"><picture><source media="(prefers-color-scheme: dark)" srcset="images/primary-dark.png"><img alt="Primary metric and guardrail" src="images/primary-light.png"></picture></a>

### 6. Where the gain comes from

The skill without the changes often points to a section instead of printing it. If an assistant followed every pointer, the gain would shrink to about 2 points.

<a href="https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/#gain"><picture><source media="(prefers-color-scheme: dark)" srcset="images/gain-dark.png"><img alt="Where the gain comes from" src="images/gain-light.png"></picture></a>

### 7. Results by request type

These come from the development set; held-out results by type stay sealed. SDK code-name questions miss the most facts in both versions.

<a href="https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/#subgroup"><picture><source media="(prefers-color-scheme: dark)" srcset="images/by-type-dark.png"><img alt="Results by request type" src="images/by-type-light.png"></picture></a>

### 8. Hook test

The new rule missed no message or brief that needed the docs; the old one missed 4 messages and 1 brief. False positives barely changed.

<a href="https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/#hooks"><picture><source media="(prefers-color-scheme: dark)" srcset="images/hooks-dark.png"><img alt="Hook test" src="images/hooks-light.png"></picture></a>

The live page also covers the answer key checks, the limits and every change made after the design froze.
