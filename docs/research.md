# Why GEM keeps the source files

GEM answers two questions for a new session. Which files establish the rules for this task? Which decisions need another look after a source changes? A record points to the original bytes. A reviewed relationship explains why one record needs another.

## What the research supports

| Source | Finding and design decision |
| --- | --- |
| [Van Clief and McDermott, ICM v2](https://arxiv.org/abs/2603.16021v2) and [ICM Architect, pinned revision](https://github.com/RinDig/icm-architect/tree/8bc2f5610d3843b3ffa31a142effe6b6337fef3c) | The folder layout can carry a sequential workflow. Upstream also supports catalogs, shelves, context maps and system maps. Preserve those files and compare against the router people actually run here. |
| [Feng et al., Graph Engineering v2](https://arxiv.org/abs/2608.21156v2) and [authors’ resource collection](https://github.com/DEEP-JLU/Awesome-Graph-Engineering/tree/7f1f8970a964b55ed9776008897dd05ffd95cd39) | The survey distinguishes tasks, agents and system state. GEM starts with source dependencies. A dependency is a reason to retrieve or review something. It grants no execution permission. |
| [Anthropic, The components of agent memory](https://www.anthropic.com/research/components-of-agent-memory) | A wiki improved the reported multi-document merger score from 73% to 87%. A mostly single-document legal task showed no clear gain. Another wiki grew larger than its corpus. Retain direct retrieval and measure packet size. |
| [Retinraj, dependency-aware context graphs v1](https://arxiv.org/abs/2611.19859v1) | In an exploratory 60-workflow set, complete-plan correctness depended on the model and the available alternative supports. GEM follows transitive dependencies and reports incomplete coverage. An affected record requires review before anyone changes it. |
| [AIP](https://github.com/zach-blumenfeld/aip/tree/86ad27f762b6aed7e660c74415c87e050c6c0408) and [AIP SkillsBench](https://github.com/zach-blumenfeld/aip-skillbench/tree/f598306475540df7cace92443da53bd8310de805) | These Apache-2.0 projects describe structured procedures and experimental comparisons. Running the benchmark introduces a harness, agent and environment costs. Revisit an adapter when an actual repeated procedure justifies it. |
| [Dev-Mem](https://github.com/HarsH-1877/Dev-Mem/tree/98c08bd364b54072c584f53235d6974b8c6e30dc) | This MIT project documents local persistence, model-assisted extraction and host integration. A network-free compiler with explicit source enrollment meets the first release's needs. |
| [Agent Skills specification](https://agentskills.io/specification) | A skill needs a matching directory name and frontmatter. Both target hosts can use one instruction file and the same installed executable. |

## Baseline and design choices

The benchmark treats the ICM router as an optional comparison. A stand-alone GEM checkout does not need it.

GEM uses exact workspace-relative source paths and full SHA-256 digests. The canonical files live in `.gem/`. Indexes can be rebuilt. A file rename requires a path update while the record ID stays stable. The first version rehashes the bounded source set to catch changes even when modification times match. Filesystem access, local Git history and connector authorization remain the host's responsibility. A trusted workspace maintainer can change canonical records. A digest detects byte changes and carries no proof of human identity.

Release packaging uses the full executable name because Ruby already owns `gem`. Python's standard library supplies the runtime. POSIX file operations are the first target. Registry publication and Windows support are outside this release.

## Gates and adoption

1. Exercise the same source corpus with direct reads, the local ICM route, lexical retrieval and graph expansion. Count required and forbidden sources independently of implementation output. Report setup, retrieval and packet costs with the sample size.
2. Check deterministic rebuilds, transitive impact, stale and missing mandatory inputs, conflicting records, identity mismatch, path containment and insufficient budgets. Review actual packet text, including its framing and citations.
3. Preview migration, apply in a disposable copy, edit a managed file and verify rollback protects the edit. Verify the original source bytes independently.
4. Use fictional onboarding workspaces to test local identity selection and keep evidence in its owning workspace. Live connector attestation, automatic memory consolidation and a procedure runtime need separate evidence.
5. Install the tested CLI and shared skill, then try a fresh process from outside the implementation directory. Replace the old discovery entry only after the new entry works. Preserve an accessible ICM rollback.

These gates test retrieval and local integrity. End-to-end agent task success, provider costs, long-term maintenance and generalized token savings require additional observations.
