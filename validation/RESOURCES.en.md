# Workspace resource baseline

> Translated from [RESOURCES.md](RESOURCES.md) (source SHA-256 `5b238551f50146bc`). The Chinese version is authoritative; if they differ, follow it.

2026-12-13, candidate bundle `v0.1.0-alpha.4`, a separate Ubuntu 24.04 x86_64 CPU host with an existing Docker runtime. Only a synthetic proxy configuration was tested: no browser client connected, no real account, Claude not started. The table is a short observation, not a product budget, minimum requirement, or performance conclusion about other products.

| Scenario | Samples | Three containers CPU median / sample peak | Three containers memory median MiB | Linux whole-machine used median MiB |
| --- | ---: | ---: | ---: | ---: |
| Chrome not installed, desktop ready | 3 | 0.41% / 0.42% | 361 | 996 |
| Chrome just installed offline, not started | 3 | 0.43% / 0.78% | 599 | 970 |
| Chrome first start, waiting at the terms window | 5 | 0.48% / 2.70% | 605 | 1056 |

Whole-machine usage was about 727 MiB at a single point before installation and about 665 MiB after stopping. Whole-machine figures use `MemTotal - MemAvailable` and container figures convert Docker stats values; the methods differ, so they cannot be added or subtracted to infer app overhead. Sampling started right after extraction without waiting for things to settle, so the difference is not attributed to Chrome being resident. Not measured: preparing the runtime from scratch, video encoding, real sign-in, app workloads, or total Mac / Windows cost.

The pinned Chrome layer is 639114820 bytes, and offline installation reported `157.0.8103.78-1`. The pre-open check refused to report ready; after opening, the first-run terms prompt was observed and not accepted on the user's behalf. The later detection function returned `first_run=true`, `running=false` for the live window tree. The window-check pass branch has only synthetic regression tests and does not prove real email or app authorization works.

## Apple Silicon native experiment · 2026-12-14

Colima VZ guest, 3 CPUs, 4 GiB memory, Ubuntu 24.04 ARM64. Example egress and a synthetic keyring were used. A separate headless Chrome on the Mac connected to a 1280×800 desktop, and the video frame count increased before and after sampling in the connected groups. The internal Chrome stayed at the first-run terms; Claude was not signed in, and its logs showed network load failures and retries. This is not a normal browsing or agent workload.

| Scenario | Samples | Containers total CPU median / peak | Containers total memory median MiB | Linux guest used median MiB |
| --- | ---: | ---: | ---: | ---: |
| Not connected, apps not started | 3 | 1.82% / 2.33% | 362 | 681 |
| Desktop video connected | 5 | 15.70% / 20.94% | 415 | 718 |
| Video connected, Chrome first-run terms | 5 | 15.54% / 22.79% | 558 | 863 |
| Video reconnected, Chrome terms and Claude window | 5 | 21.22% / 23.03% | 810 | 1158 |
| Video disconnected, both apps still running | 5 | 11.32% / 12.76% | 784 | 1141 |

During the first two-app sampling Claude exited midway; that group has no complete report and is not counted. In the two-app video group completed after reopening, the Chrome and Claude container memory medians were about 132 and 226 MiB. These numbers exclude Mac-side virtualization overhead and the browser client, so they cannot set a whole-machine resource budget. Each group lasted only about 8–15 seconds, with no same-condition comparison against other products.

The native entry is `mac/Harbor.command resources --samples 5`; the equivalent inside the guest is `./harbor resources --experimental-arm64 --samples 5 --json`. Native apps are matched by container identity and workspace labels and rechecked after each round; when an app exits, is added, or a different container is used, no complete sample is published. Older guests do not have this option.

## Repeatable measurement

On a test deployment whose identity has been checked, run `./harbor resources --samples 5 --json`, with 1–30 samples. Each run takes one Docker stats snapshot, waiting an extra second between rounds. It computes the median and sample peak per service and per-round total; 100% CPU is about one logical core. Missing, duplicate or non-running services refuse a complete report. Labels are recorded by the operator; the command does not inspect clients or page content.

A formal comparison fixes hardware, version, resolution and task, records two baselines (idle host and existing runtime), then measures separately: internal Chrome installed but not started, entering the desktop, normal browsing, Claude and Chrome open together, tasks continuing after disconnect, reconnect time, and explicit stop. Each group records warm-up time, repetitions, whole-machine CPU and memory, runtime and client increments, disk and startup time. Tasks and data are checked before and after disconnect; unmeasured items are left blank. Only same-condition data is used to choose a default runtime.
