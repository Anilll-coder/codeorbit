# Pre-registration: agent test on SWE-bench Verified

Written and committed **before any run of this test**. The commit that adds this
file is the timestamp. Anything done differently later is listed under
*Deviations* at the end, with the reason. Every result is reported, whatever it
shows.

## Question

Does giving a coding agent CodeOrbit's MCP tools make it name the function a
real bug fix changed more often, and at what cost in tokens?

**Hypothesis (H1):** with CodeOrbit, the agent names a function the fix changed
on more issues than without it. Secondary: it uses fewer input tokens per issue
it gets right.

## Issues

- **Dataset:** SWE-bench Verified (`SWE-bench/SWE-bench_Verified`, test split,
  downloaded file SHA-256 `36208eba...0a94`).
- **Excluding every issue that is also in SWE-bench Lite** (Lite file SHA-256
  `59059054...3268`), so no issue has been used by any earlier run of ours:
  407 remain.
- **Main sample:** 100 of the 407, chosen by
  `--split verified --exclude-split lite --sample 100 --seed 3` (listed below).
- **Pilot:** 3 issues outside the main sample, only to check the pipeline:
  `psf__requests-1921`, `pytest-dev__pytest-7205`, `pytest-dev__pytest-10081`.
  The pilot's outcomes are not results and change nothing below.

## Conditions

Each issue is given to the agent twice, each time in a fresh conversation, in
alternating order:

- **without:** the agent's ordinary read-only tools (search text, read a file,
  list a directory).
- **with:** the same tools plus CodeOrbit's MCP tools (`explore`, `search`,
  `node`, `outline`, `impact`) and the server's instructions.

The agent must answer with up to 5 locations written `path:Function` or
`path:Class.method`. It cannot run code or tests.

## Models

1. **qwen3:14b** (open, local) through Ollama on Kaggle (2 x NVIDIA T4), with
   `scripts/agent_eval.py`: temperature 0, fixed seed, thinking off, 16,384-token
   context, at most 20 turns, at most 12,000 characters per tool result.
2. **OpenCode** (a real, open-source coding agent; version recorded in the run)
   with the free hosted model `opencode/big-pickle`, run non-interactively
   (`opencode run`) on an ordinary laptop with `scripts/cli_agent_eval.py --agent
   opencode`. Tools: OpenCode's read, grep, glob and list in *without*, plus
   CodeOrbit's MCP server in *with*; edit, bash, web, sub-agents and the rest are
   denied; at most 20 agentic steps (`steps: 20`). Two differences from the
   Kaggle run, both fixed in advance: CodeOrbit runs **without embeddings** (a
   laptop CPU cannot embed these repositories in reasonable time), so its tools
   rank with name search and BM25 only; and the provider does not publish which
   model `big-pickle` is, so the result is reported as "a free hosted model"
   with its OpenCode identifier. A service error (an unavailable model, a
   network failure) is retried once and then stops the run to be resumed; it is
   never recorded as a failed answer. If the model is withdrawn before the run
   finishes, the result covers the issues completed, in the fixed order of the
   sample, and is reported as such.

CodeOrbit version: the commit recorded in each run's `meta.json`; no change to
CodeOrbit's retrieval or tools is made between the start of the first main run
and the end of the last.

## Measures

- **Primary:** a function the fix changed is among the agent's answers.
  Gold functions: the outermost function or method containing each line the
  fix changed, at the issue's commit (`scripts/swebench.py`), as in all our
  SWE-bench work.
- **Secondary:** the changed function as the first answer; all changed
  functions named; the changed file named; input tokens per issue (the whole
  conversation, every turn, as an API bills it); input tokens per success;
  output tokens; turns; seconds; whether an answer was given.

## Analysis

- Per model, *with* vs *without* on the same issues, paired.
- Primary: exact two-sided McNemar test on the issues where exactly one
  condition succeeds; significance level 0.05. One test per model; no other
  test is used to claim H1.
- Secondary: paired bootstrap 95% intervals (10,000 resamples) for differences;
  results split by whether the issue names a gold function (named / unnamed)
  are reported as exploratory.
- Issues that fail setup (checkout, indexing) are excluded from both conditions
  and listed by ID. No issue is excluded for any other reason.

## Second sample: other languages (added before any run on it)

The 100 issues above are all Python. To test the same question in the other
languages CodeOrbit supports, a second sample is run by **both agents** with the
same conditions, measures and analysis, reported separately (one McNemar test
per agent per sample; the two samples are never pooled):

- **Dataset:** SWE-bench Multilingual (`SWE-bench/SWE-bench_Multilingual`, test
  split, downloaded file SHA-256 `7d0c845f...`). It was used before only for
  retrieval scores, where nothing was tuned on it; no agent has seen it.
- **Sample:** 100 of its 300 issues, chosen by
  `--split multilingual --sample 100 --seed 3`: Rust 15, JavaScript/TypeScript
  15, PHP 15, Ruby 15, C/C++ 14, Java 13, Go 12, and 1 whose fix touches no
  supported code file (excluded under the setup rule); 32 projects. Listed below.
- **Pilot:** 3 issues outside the sample, only to check the pipeline:
  `gin-gonic__gin-3741` (Go), `google__gson-2061` (Java), `sharkdp__bat-1892`
  (Rust).

### Multilingual sample (100 issues)

1. `apache__lucene-11760` (Java)
2. `apache__lucene-12022` (Java)
3. `apache__lucene-12196` (Java)
4. `apache__lucene-13301` (Java)
5. `astral-sh__ruff-15330` (Rust)
6. `astral-sh__ruff-15356` (Rust)
7. `astral-sh__ruff-15394` (Rust)
8. `astral-sh__ruff-15443` (Rust)
9. `axios__axios-4731` (JS/TS)
10. `axios__axios-4738` (JS/TS)
11. `axios__axios-6539` (JS/TS)
12. `babel__babel-15649` (JS/TS)
13. `babel__babel-16130` (JS/TS)
14. `briannesbitt__carbon-2665` (PHP)
15. `briannesbitt__carbon-2752` (PHP)
16. `briannesbitt__carbon-3041` (PHP)
17. `briannesbitt__carbon-3103` (PHP)
18. `caddyserver__caddy-5870` (Go)
19. `caddyserver__caddy-6345` (Go)
20. `facebook__docusaurus-10309` (JS/TS)
21. `fastlane__fastlane-19304` (Ruby)
22. `fastlane__fastlane-20642` (Ruby)
23. `fastlane__fastlane-20958` (Ruby)
24. `fastlane__fastlane-21857` (Ruby)
25. `fluent__fluentd-3328` (Ruby)
26. `fluent__fluentd-3616` (Ruby)
27. `fluent__fluentd-3640` (Ruby)
28. `fluent__fluentd-4311` (Ruby)
29. `fluent__fluentd-4655` (Ruby)
30. `fmtlib__fmt-2317` (C/C++)
31. `fmtlib__fmt-3158` (C/C++)
32. `fmtlib__fmt-3248` (C/C++)
33. `gin-gonic__gin-2755` (Go)
34. `gohugoio__hugo-12204` (no supported code file)
35. `gohugoio__hugo-12343` (Go)
36. `gohugoio__hugo-12448` (Go)
37. `gohugoio__hugo-12768` (Go)
38. `google__gson-1093` (Java)
39. `google__gson-2479` (Java)
40. `hashicorp__terraform-34580` (Go)
41. `hashicorp__terraform-34900` (Go)
42. `hashicorp__terraform-35611` (Go)
43. `jekyll__jekyll-8167` (Ruby)
44. `jekyll__jekyll-9141` (Ruby)
45. `jqlang__jq-2598` (C/C++)
46. `jqlang__jq-2650` (C/C++)
47. `jqlang__jq-2658` (C/C++)
48. `laravel__framework-48573` (PHP)
49. `laravel__framework-48636` (PHP)
50. `laravel__framework-52451` (PHP)
51. `laravel__framework-53696` (PHP)
52. `laravel__framework-53914` (PHP)
53. `mrdoob__three.js-25687` (JS/TS)
54. `mrdoob__three.js-26589` (JS/TS)
55. `nushell__nushell-12950` (Rust)
56. `php-cs-fixer__php-cs-fixer-7523` (PHP)
57. `php-cs-fixer__php-cs-fixer-7875` (PHP)
58. `php-cs-fixer__php-cs-fixer-8256` (PHP)
59. `phpoffice__phpspreadsheet-3469` (PHP)
60. `phpoffice__phpspreadsheet-4114` (PHP)
61. `phpoffice__phpspreadsheet-4214` (PHP)
62. `preactjs__preact-3345` (JS/TS)
63. `preactjs__preact-3562` (JS/TS)
64. `preactjs__preact-3567` (JS/TS)
65. `preactjs__preact-3763` (JS/TS)
66. `preactjs__preact-4152` (JS/TS)
67. `preactjs__preact-4182` (JS/TS)
68. `projectlombok__lombok-3215` (Java)
69. `projectlombok__lombok-3312` (Java)
70. `projectlombok__lombok-3350` (Java)
71. `projectlombok__lombok-3479` (Java)
72. `projectlombok__lombok-3486` (Java)
73. `projectlombok__lombok-3571` (Java)
74. `projectlombok__lombok-3674` (Java)
75. `prometheus__prometheus-11859` (Go)
76. `prometheus__prometheus-12874` (Go)
77. `prometheus__prometheus-15142` (Go)
78. `redis__redis-10068` (C/C++)
79. `redis__redis-11279` (C/C++)
80. `redis__redis-11734` (C/C++)
81. `redis__redis-12272` (C/C++)
82. `redis__redis-12472` (C/C++)
83. `redis__redis-13115` (C/C++)
84. `rubocop__rubocop-13393` (Ruby)
85. `rubocop__rubocop-13431` (Ruby)
86. `rubocop__rubocop-13503` (Ruby)
87. `rubocop__rubocop-13579` (Ruby)
88. `sharkdp__bat-2393` (Rust)
89. `sharkdp__bat-2835` (Rust)
90. `tokio-rs__axum-734` (Rust)
91. `tokio-rs__axum-2096` (Rust)
92. `tokio-rs__tokio-4384` (Rust)
93. `tokio-rs__tokio-4867` (Rust)
94. `tokio-rs__tokio-6603` (Rust)
95. `tokio-rs__tokio-6724` (Rust)
96. `uutils__coreutils-6682` (Rust)
97. `uutils__coreutils-6731` (Rust)
98. `valkey-io__valkey-1499` (C/C++)
99. `valkey-io__valkey-1842` (C/C++)
100. `vuejs__core-11589` (JS/TS)

## Follow-up

A larger follow-up may be run after this test. If it is, it uses issues outside
this sample, is pre-registered separately before it starts, and is reported in
full whatever this test or it shows. Its results are never pooled with these
100 issues.

## Main sample (100 issues)

1. `astropy__astropy-7606`
2. `astropy__astropy-7671`
3. `astropy__astropy-14096`
4. `astropy__astropy-14309`
5. `astropy__astropy-14539`
6. `django__django-10097`
7. `django__django-10973`
8. `django__django-10999`
9. `django__django-11066`
10. `django__django-11211`
11. `django__django-11239`
12. `django__django-11265`
13. `django__django-11551`
14. `django__django-11734`
15. `django__django-11820`
16. `django__django-12155`
17. `django__django-12262`
18. `django__django-12304`
19. `django__django-12406`
20. `django__django-12419`
21. `django__django-13012`
22. `django__django-13112`
23. `django__django-13128`
24. `django__django-13516`
25. `django__django-13820`
26. `django__django-14007`
27. `django__django-14170`
28. `django__django-14311`
29. `django__django-14349`
30. `django__django-14725`
31. `django__django-15022`
32. `django__django-15037`
33. `django__django-15161`
34. `django__django-15277`
35. `django__django-15375`
36. `django__django-15499`
37. `django__django-15916`
38. `django__django-16032`
39. `django__django-16136`
40. `django__django-16263`
41. `django__django-16560`
42. `django__django-16612`
43. `django__django-16662`
44. `django__django-16877`
45. `django__django-16899`
46. `django__django-16901`
47. `django__django-17029`
48. `django__django-17084`
49. `matplotlib__matplotlib-20488`
50. `matplotlib__matplotlib-20826`
51. `matplotlib__matplotlib-21568`
52. `matplotlib__matplotlib-22871`
53. `matplotlib__matplotlib-24177`
54. `matplotlib__matplotlib-25122`
55. `matplotlib__matplotlib-25960`
56. `psf__requests-2931`
57. `psf__requests-6028`
58. `pydata__xarray-2905`
59. `pydata__xarray-3305`
60. `pydata__xarray-3677`
61. `pydata__xarray-4695`
62. `pydata__xarray-6938`
63. `pylint-dev__pylint-4970`
64. `pytest-dev__pytest-5262`
65. `pytest-dev__pytest-5631`
66. `pytest-dev__pytest-5787`
67. `pytest-dev__pytest-6197`
68. `pytest-dev__pytest-6202`
69. `pytest-dev__pytest-10051`
70. `scikit-learn__scikit-learn-10908`
71. `scikit-learn__scikit-learn-11310`
72. `scikit-learn__scikit-learn-11578`
73. `scikit-learn__scikit-learn-12682`
74. `scikit-learn__scikit-learn-13124`
75. `scikit-learn__scikit-learn-13328`
76. `scikit-learn__scikit-learn-14496`
77. `scikit-learn__scikit-learn-14629`
78. `scikit-learn__scikit-learn-14710`
79. `scikit-learn__scikit-learn-25973`
80. `scikit-learn__scikit-learn-26194`
81. `sphinx-doc__sphinx-7440`
82. `sphinx-doc__sphinx-7748`
83. `sphinx-doc__sphinx-7757`
84. `sphinx-doc__sphinx-7910`
85. `sphinx-doc__sphinx-9230`
86. `sphinx-doc__sphinx-9258`
87. `sphinx-doc__sphinx-9281`
88. `sphinx-doc__sphinx-9320`
89. `sympy__sympy-13877`
90. `sympy__sympy-14248`
91. `sympy__sympy-14976`
92. `sympy__sympy-15809`
93. `sympy__sympy-16766`
94. `sympy__sympy-17318`
95. `sympy__sympy-18211`
96. `sympy__sympy-20916`
97. `sympy__sympy-21596`
98. `sympy__sympy-22080`
99. `sympy__sympy-23413`
100. `sympy__sympy-23534`

## Deviations

- Before any run: the second agent was changed from Claude Code (Sonnet) to
  OpenCode with a free hosted model, because the project's aim is to help free
  and small models, and a subscription model's usage limits would have stretched
  200 sessions over days. Claude Code remains supported by the harness
  (`--agent claude`) but is not part of this test.
- After the qwen3:14b pilot, before its main run: in the pilot, qwen3:14b gave no
  answer in all 3 *without* runs, and the harness could not show why. On the
  forced final turn, a model that writes its locations as text instead of
  calling `finish` is now scored on those locations (stop reason `text_answer`),
  in both conditions alike, and the final message's text is saved with every
  run. The earlier qwen3:8b run used the previous rule (text on the final turn
  counted as no answer).
- Kaggle quota (7.4 h left): the qwen3:14b pilots were not re-run after that fix,
  and the Multilingual pilot was not run for qwen3:14b. Its Multilingual sample
  runs first, in one session under one time budget; its Verified sample runs
  after the quota resets. Issues not reached are resumed later in the same fixed
  order and reported as such.
- After the qwen3:14b Multilingual result (CodeOrbit used more input tokens
  per issue, 98k vs 54k), a new CodeOrbit version was made (f52e06d: shorter
  server instructions and tool descriptions, lighter repeat explores, capped
  node and impact output, a "Best match" line). The pre-registered tests above
  keep the version they started with: the OpenCode run finishes on a frozen copy
  of 7d8ad89. The new version is tried first on 30 dev issues outside each main
  sample (`--exclude-sample 100 --exclude-seed 3 --sample 30 --seed 5`), and any
  claim about it is made only on a fresh sample pre-registered here before it
  runs, never on the issues above.
  The dev issues for qwen3:14b: 30 Multilingual (`--exclude-sample 100
  --exclude-seed 3 --sample 30 --seed 5`), and a mixed set of 15 Python
  (Verified minus Lite, `--exclude-sample 100 --exclude-seed 3 --sample 15
  --seed 5`) plus 15 JavaScript/TypeScript (Multilingual, `--exclude-sample 100
  --exclude-seed 3 --exclude-next 30:5 --langs javascript,typescript --sample 15
  --seed 7`); Verified has no JavaScript or TypeScript. For OpenCode with
  deepseek-v4.1-flash-free: 30 Verified dev issues (as above, `--sample 30`).
- 2026-11-27: the OpenCode (big-pickle) run did not test 7d8ad89. The harness
  started the MCP server as whatever `codeorbit` was first on PATH, and that was
  an older CodeOrbit 0.1.0 installed on 2026-11-11 (its mcp_server.py matches
  commits up to dea91f3; it has no rank.py, so no fusion ranking). Every
  with-CodeOrbit session in that run used it. Found while adding a new MCP
  profile that the sessions never saw. The run was stopped at 73 of 100 issues
  and is reported as it is, as a result for that older build, not as the
  pre-registered test of 7d8ad89. The harness now launches the server with its
  own interpreter (341804e) and records which code the server imports
  (`run.mcp_code` in meta.json); a resume refuses if that code changed. The
  Kaggle qwen3 runs (agent_eval.py, no installed copy) are not affected.

## Second test: the revised CodeOrbit on fresh issues (added before any run on them)

The revised version (f52e06d and later; ranking unchanged, less context per
turn) is tested on 200 issues none of the runs above touched, replacing the
30-issue dev check. Conditions, measures and analysis are as above; the result is
reported in full whatever it shows and never pooled with the first test.

- **Multilingual-2, 100 issues:** the Multilingual issues outside the first
  sample, fix mostly in Go, Java, Rust, PHP, Ruby, C or C++ (`--split
  multilingual --exclude-sample 100 --exclude-seed 3 --langs
  go,java,rust,php,ruby,c,cpp --sample 100 --seed 11`; Go 20, Ruby 18, Java 16,
  Rust 16, C 16, PHP 13, C++ 1; 33 projects; ids sha256 `6f071965d606dbf1…`).
- **Mixed-2, 100 issues:** 72 Python issues (`--split verified --exclude-split
  lite --exclude-sample 100 --exclude-seed 3 --sample 72 --seed 11`; 9 projects;
  `f9b1e3194718c89a…`) and every JavaScript/TypeScript issue outside the first
  Multilingual sample (`--split multilingual --exclude-sample 100 --exclude-seed
  3 --langs javascript,typescript`; 15 JavaScript, 13 TypeScript; 7 projects;
  `edd826f2cad7b13b…`). Verified has no JavaScript or TypeScript, so those come
  from Multilingual. Reported together and per part.
- **Models:** qwen3:14b (Kaggle) on both; OpenCode with
  deepseek-v4.1-flash-free (laptop) on Mixed-2.
- The id hash is over the sorted instance ids joined by newlines.
- OpenCode run (big-pickle): after a resume from a relative folder path, OpenCode
  could not find its config file and ran 33 sessions (17 issues) with its default
  permissions - bash, web search and web fetch allowed in both conditions. Those
  sessions were deleted unread for scoring and their issues rerun; the harness now
  uses absolute paths and stops if any denied tool is ever used.

### Added 2026-11-27, before any run on it: gpt-oss:20b on the same 200 issues

- **Model:** gpt-oss:20b (Ollama, Kaggle 2×T4), on Multilingual-2 and Mixed-2
  exactly as defined above. Its reasoning cannot be switched off, so it runs at
  Ollama's lowest effort (`think: "low"`) with an output cap of 4,096 tokens per
  turn (1,024 for the other models), because reasoning tokens count against the
  cap. Its reasoning is sent back on later turns and counted in the context.
  Same tools, prompts, turn limit and context window as qwen3:14b.
- **CodeOrbit version:** the code on main when the Kaggle run starts (the
  notebook prints the commit). The default MCP profile, not `--lean`.
- **Check first:** the notebook runs 7 pilot issues outside every main sample
  (Python: psf__requests-1921, pytest-dev__pytest-7205, pytest-dev__pytest-10081;
  gin-gonic__gin-3741, google__gson-2061, sharkdp__bat-1892; JavaScript:
  axios__axios-4731, from the first Multilingual sample). The main run starts only
  if every pilot session ran, at least half answered in each condition, and the
  with-CodeOrbit sessions called CodeOrbit. Pilot results are not part of the test.
- Reported in full whatever it shows, per sample and per part, never pooled with
  the qwen3:14b or OpenCode results.

### Added 2026-11-28, before any run on it: the lean profile with Claude Code (Sonnet)

`codeorbit mcp --lean` (two tools, grep-sized answers; codeorbit/mcp_lean.py at
the commit that adds this entry) was tuned on 16 dev issues (10 Verified,
`--exclude-split lite --exclude-sample 100 --exclude-seed 3 --sample 10 --seed
41`; 6 from lucene, druid and terraform). Five versions were tried there; the
fourth is kept. Its claim (fewer input tokens than grep alone at the same
accuracy, for a strong model) is tested on 30 issues no lean run touched:

- 20 Verified (not Lite, not the first sample, not the dev 10; seed 61; ids
  sha256 `069adddfc9be403e…`): astropy__astropy-13453 django__django-10880 django__django-11555 django__django-12209 django__django-14011 django__django-14122 django__django-14373 django__django-15268 django__django-16938 matplotlib__matplotlib-24637 matplotlib__matplotlib-26113 matplotlib__matplotlib-26342 matplotlib__matplotlib-26466 pydata__xarray-3993 pytest-dev__pytest-7236 sphinx-doc__sphinx-7985 sphinx-doc__sphinx-8638 sphinx-doc__sphinx-9602 sphinx-doc__sphinx-9711 sympy__sympy-19954
- 10 Multilingual from large repos (lucene, terraform, prometheus, hugo, ruff,
  babel; not in any Sonnet run; seed 61; `3a5ac8f402672e61…`): apache__lucene-12022 astral-sh__ruff-15394 astral-sh__ruff-15443 babel__babel-13928 babel__babel-14532 gohugoio__hugo-12204 gohugoio__hugo-12448 prometheus__prometheus-11859 prometheus__prometheus-12874 prometheus__prometheus-9248
- Claude Code, Sonnet, both conditions, the harness defaults; mean and median
  input tokens, cost, function found. Reported whatever it shows.

### Added 2026-11-28, before any run on it: CodeOrbit as a prompt hook (Claude Code, Sonnet)

`codeorbit hook` (codeorbit/hook.py, commit ee0d04c) adds the lean `find`
answer for the user's request to the prompt through Claude Code's
UserPromptSubmit hook: no CodeOrbit tools, no tool definitions. One version was
run on the 16 dev issues above (not tuned there). Claim to test: fewer input
tokens than grep alone at the same accuracy, for a strong model. Tested on the
same 30 held-out issues as the lean profile (listed above; no hook run has
touched them), Claude Code with Sonnet, `cli_agent_eval.py --inject`, both
conditions, harness defaults. Mean and median input tokens, cost, function
found; reported whatever it shows.
- 2026-11-28, deviation: the first gpt-oss:20b session stopped early. Ollama
  answered HTTP 500 on a turn (gpt-oss output it could not parse as a tool call),
  and the harness ended the whole run on any Ollama error: Multilingual-2 after
  20 issues, the Python part after 30; the JS/TS part finished. The harness now
  retries such a turn with the next seeds (up to 3); if it still fails, that
  session ends as `server_error`, counted as unanswered, and the run goes on.
  The stopped runs are resumed in the same order with this change; nothing
  already recorded is rerun or dropped.

### Outcomes (recorded after the runs)

- Lean profile, 30 held-out issues (runs 20261128T133639Z, 20261128T135727Z):
  function found 25 → 26 of 28; mean input tokens 43,076 → 41,947 (paired
  difference −1,129, 95% bootstrap CI −9,290 to +4,852); median 29,111 →
  29,550; cost $2.01 → $1.81. The claim is not supported: no measurable token
  saving.
- Prompt hook, the same 30 issues (runs 20261128T144755Z, 20261128T150818Z):
  function found 25 → 26 of 28 (1 / 0); mean input tokens 37,988 → 32,812
  (paired difference −5,176, 95% bootstrap CI −10,587 to −971; fewer on 18 of
  30); median 28,512 → 25,904; turns 135 → 120; cost $1.83 → $1.79. The claim
  is supported for tokens; accuracy is unchanged and cost about the same.
  Python 20: −2,482 (CI −6,133 to +1,018). Large repos 10: −10,565 (CI −24,130
  to −1,293).
- Hook run, deviation: the last large-repo issue (prometheus-12874) was resumed
  after `codeorbit/upgrade.py` changed (6799b49), and the harness refuses to
  resume on changed code. upgrade.py is not used by the hook or the harness;
  it was put back to its be68769 version for that one issue, the code hash
  matched the run's recorded one, and it was restored afterwards.
- 2026-11-29, gpt-oss:20b deviation: the resume after the HTTP-500 stop did not
  find the earlier runs (no `resuming` line in the log), so the session reran
  the second test from the first issue, with the retry fix throughout. The
  complete rerun is the one analysed. The earlier partial runs (78 pairs) are
  kept as they are and compared with the rerun on the issues both have.

### Added 2026-11-29, before any run on it: replicating the prompt hook (Claude Code, Sonnet)

The hook cut Sonnet's input tokens on the first 30 held-out issues (outcome
above). Replication with the current code (commit 2309639; codeorbit/hook.py is
unchanged since that test) on 30 issues that no run of any model has touched
(every id in bench/agent_runs and the Kaggle tests' samples excluded;
scratchpad pick, random.Random(71)):

- 20 Verified, not Lite (sha256 `7d38c34d5664aa46…`): astropy__astropy-13977 astropy__astropy-8707 django__django-11276 django__django-11790 django__django-13195 django__django-13417 django__django-13513 django__django-14404 django__django-15525 django__django-15973 matplotlib__matplotlib-25479 pydata__xarray-4075 pydata__xarray-4356 pydata__xarray-4629 pydata__xarray-6992 scikit-learn__scikit-learn-13135 sphinx-doc__sphinx-10323 sphinx-doc__sphinx-9673 sympy__sympy-15976 sympy__sympy-23824
- 10 Multilingual from large repos. The six repos used before have only one
  unused issue left, so these come from ten other large repos, named before
  sampling: laravel/framework, mrdoob/three.js, redis/redis,
  prometheus/prometheus, nushell/nushell, micropython/micropython,
  fastlane/fastlane, rubocop/rubocop, projectlombok/lombok,
  javaparser/javaparser (`25c75857e07f63ec…`): fastlane__fastlane-19207 javaparser__javaparser-4561 laravel__framework-52684 laravel__framework-53206 micropython__micropython-10095 mrdoob__three.js-27395 nushell__nushell-12901 nushell__nushell-13246 nushell__nushell-13831 rubocop__rubocop-13375
- Claude Code, Sonnet, `cli_agent_eval.py --inject`, both conditions,
  harness defaults. Same claim and measures as before: mean and median input
  tokens (paired difference, 95% bootstrap CI), cost, function found. The
  replication succeeds if the mean paired difference is below zero with its CI
  excluding zero; reported whatever it shows.
- 2026-11-29, harness change for later runs (not the gpt-oss second test, whose
  session cloned the code before it): in the first part of that test (78
  pairs), 90% of the extra input tokens with CodeOrbit came from 21 sessions
  where gpt-oss:20b kept answering without a usable tool call (338 such turns
  with CodeOrbit, 56 without) until the 20-turn cap - empty replies, or the
  answer written as text (`finish({...})`, `finish: {...}`, a bare
  `{"locations": [...]}`). The harness now reads those text shapes as calls,
  asks for the answer after 3 such turns in a row (both conditions), and keeps
  up to 3 of them per session to show what the model sent.
- Replication outcome (runs 20261129T082935Z, 20261129T084636Z, 30 issues):
  function found 29 → 29 (0 / 0), file found 30 → 30; mean input tokens
  29,352 → 28,797 (paired difference −555, 95% bootstrap CI −2,974 to +1,769;
  fewer on 16 of 30); median 27,641 → 27,632; turns 120 → 105; cost $1.45 →
  $1.51. **The replication fails**: the CI includes zero. Not pre-registered,
  for context only: over all 60 hook issues the mean difference is −2,866
  (CI −5,949 to −408), −8.5% of input tokens; split by what grep alone cost,
  the costlier 30 issues show −13% and the cheaper 30 none, but a split on the
  without-condition's own tokens favours a negative difference by regression
  to the mean, so this is a hypothesis, not a finding. These replication issues
  were cheaper for grep alone than the first test's (mean 29k vs 38k; large
  repos 34k vs 58k).
- gpt-oss:20b second-test outcome (runs 20261129T043648Z, 20261129T072632Z,
  20261129T092630Z; 199 pairs, 195 with a function target): function found
  26% → 35% (29 gained / 12 lost, exact McNemar p = 0.012; 95% CI of the
  difference +3% to +15%); first answer 26% → 33% (p = 0.038); file found
  69% → 72% (p = 0.30). By part: Multilingual 20% → 31% (p = 0.041), Python
  39% → 48% (p = 0.21), JS/TS 12% → 15% (p = 1.0). Issues that name code
  35% → 51% (p = 0.008); issues that do not 21% → 25% (p = 0.41). Median
  input tokens 27,934 → 40,348 (CI of the mean difference +5,115 to +18,091);
  tokens per success 163,753 → 156,616. The accuracy claim is supported; the
  model used more tokens per issue with CodeOrbit. Turns with no usable tool
  call: 336 without, 752 with; on the 146 pairs where neither session got
  stuck (fewer than 5 such turns), median input tokens 24,583 → 30,804.

### Added 2026-11-29, before any run on it: gpt-oss:20b with the ranked code in the issue (`--profile inject`)

Exploration first (dev mode, runs 20261129T133108Z, 20261129T143051Z,
20261129T151050Z; 60 issues, ids sha256 `fdbb97b11e2f2712…`, harness with the
3-turn stall fix, commit 1863d53). No CodeOrbit tools; the ranked code is put
in the first message. Function found 20 → 19 (4 gained / 5 lost); mean input
tokens −7,800 per issue (95% bootstrap CI −14,817 to −788), −19%; turns 603 →
475; fewer tokens on 40 of 60. Multilingual gained (28% → 38%), Python and
JS/TS lost on issues that do not name code (33% → 14%, 0 / 4). Exploration,
not a claim.

Test: `MODE='main2'`, `PROFILE='inject'`, gpt-oss:20b, both conditions, the
same 200 issues as the second test. 40 of them were in the dev run above, so
the analysis is on the other ~160 only (dev ids excluded by the hash above).

- Primary: the mean paired input-token difference (with − without) is below
  zero with its 95% bootstrap CI excluding zero.
- Accuracy: function found, exact McNemar; accuracy is said to hold if the
  95% CI of the difference has its lower bound above −5 points.
- Also reported: median tokens, turns, tokens per success, named vs unnamed
  issues, and each part (Multilingual, Python, JS/TS). Reported whatever it
  shows.

### Added 2026-12-02, before any run on it: Claude Code (Sonnet) with the hook in a continuing session

Every test so far gave each issue a fresh session. In daily use one session
takes request after request, and the context it carries grows. Whether the
hook's effect grows, holds or vanishes there is tested with `--chain 5`
(scripts/cli_agent_eval.py, commit 094e8f2): per repository one Claude Code
session is given 5 issues in the order they were reported; between issues the
checkout moves to the next issue's commit and is re-indexed, and the session
keeps what it read. The hook remembers per session what it already showed
(codeorbit/hook.py) and sends only what is new or has moved.

- Issues: 30 SWE-bench Verified issues outside Lite that no run has touched
  (all of bench/agent_runs, the Kaggle samples and the dev lists excluded): 6
  repositories drawn at random from those with 5 or more unused issues, and 5
  consecutive unused issues from each (random.Random(83)); sha256 of the ids
  `8b58e5ef6350b3f7…`: astropy__astropy-7166 astropy__astropy-7336
  astropy__astropy-8872 astropy__astropy-13236 astropy__astropy-13579
  django__django-11149 django__django-11206 django__django-11292
  django__django-11299 django__django-11400 pydata__xarray-3095
  pydata__xarray-3151 pydata__xarray-4966 pydata__xarray-7229
  pydata__xarray-7233 scikit-learn__scikit-learn-10844
  scikit-learn__scikit-learn-12585 scikit-learn__scikit-learn-12973
  scikit-learn__scikit-learn-14141 scikit-learn__scikit-learn-15100
  sphinx-doc__sphinx-8035 sphinx-doc__sphinx-8056 sphinx-doc__sphinx-8120
  sphinx-doc__sphinx-8265 sphinx-doc__sphinx-8269 sympy__sympy-14711
  sympy__sympy-15017 sympy__sympy-15349 sympy__sympy-16450 sympy__sympy-16886
- Claude Code, Sonnet, `--inject --chain 5`, both conditions, harness
  defaults. The hook's settings are its defaults at the commit the run
  records; a change found on the dev issues before this run is recorded here
  first.
- Primary: input tokens per issue (that request's billed input, which
  includes re-reading the session so far), mean paired difference with a 95%
  bootstrap CI resampling whole chains (6 clusters). Also: total cost per
  chain, function found (McNemar), and the difference by position 1-5 in the
  chain - whether the effect grows or shrinks as the session goes on.
- A mechanics pilot (does `--resume` keep the session, does the hook see the
  same session id) runs first on 2 issues already used in the dev runs; it is
  not analysed.
- 2026-12-02, before the chain run: on the 60 gpt-oss dev issues the default
  hook gave Sonnet −10.9% input tokens (CI −7,842 to +361), −7% cost, function
  found 55 = 55 (runs 20261202T152328Z, 20261202T154001Z); a variant with two
  40-line excerpts did not beat it (+5.1% tokens against the default, runs
  20261202T163519Z, 20261202T164737Z). The chain test uses the default hook.
- Chain outcome (run 20261202T172139Z, 30 issues, 6 chains, one session id per
  chain and condition throughout): mean input tokens per issue 63,284 →
  51,397, paired difference −11,886 (95% cluster bootstrap over chains
  −26,700 to −1,058), −18.8%; fewer on 17 of 30. **The primary claim is
  supported.** Function found 29 → 29 (0 / 0). Cost $3.82 → $3.62 (−5%):
  the tokens saved are mostly cache reads, billed at a tenth of the input
  price, while output tokens were equal (27,559 vs 27,558). By position the
  difference is +1,286, +1,956, −10,735, −14,900, −37,039 (positions 1-5,
  6 issues each): no saving on the first two requests of a session, a growing
  one after. Leaving out one chain at a time the saving is −9% (without
  xarray, the largest) to −22%. With 6 chains the position trend is
  descriptive, not tested.
- Held-out inject outcome (runs 20261203T125938Z, 20261203T152926Z,
  20261203T171923Z, commit c0a2f1f; 199 pairs, the 40 dev ids left out, 159
  analysed): mean paired input-token difference −1,124 per issue (−3.4%; 95%
  bootstrap CI −6,681 to +4,437; fewer on 89 of 159); median 18,998 → 21,904.
  **The primary claim is not supported.** Function found 30% → 35% (22 / 15,
  exact McNemar p = 0.32; CI of the difference −3 to +12 points): **accuracy
  holds** by the rule above. By part: Multilingual 15% → 25%, tokens −17.5%
  (CI −14,703 to +1,113); Python 48% → 48%, +12.6% (CI spans zero); JS/TS
  (8 issues) 38% → 25%. Named issues 42% → 55% (p = 0.064), unnamed 22% → 20%.
  Tokens per success 110,014 → 92,764; turns 1,410 → 1,319. Sessions at the
  20-turn cap: 14 without, 10 with; the 10 most costly pairs for CodeOrbit add
  850k tokens and the 10 cheapest save 795k, so a few capped sessions decide
  the mean.
