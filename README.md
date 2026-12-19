# IntelFactor Production Proof

[![Python tests](https://github.com/tonesgainz/intelfactor-production-proof/actions/workflows/tests.yml/badge.svg)](https://github.com/tonesgainz/intelfactor-production-proof/actions/workflows/tests.yml)

Can a reviewer verify that a factory corrected an obsolete label? This Evidence Passport demo checks two snapshots of the same synthetic production lot. It reports outstanding issues and leaves the release decision to a person.

**Reviewing a real order?** [Explore IntelFactor’s paid Order Assurance Pilot](https://www.intelfactor.ai/pilot/). We review the evidence for one production lot and flag missing or conflicting records in an Evidence Passport. You decide whether to ship.

## Compare the reports

Use Python 3.12 with the standard library. No installation of packages or credentials is required.

```sh
git clone https://github.com/tonesgainz/intelfactor-production-proof.git
cd intelfactor-production-proof
python3 passport.py examples/ready.json examples/evidence
python3 passport.py examples/blocked.json examples/evidence
```

Look at the first field in each JSON report, `blockers`. **The second command intentionally exits with code 1.**

| Input | What the reviewer sees | Exit |
| --- | --- | --- |
| [Ready](examples/ready.json) | Empty blocker list. Rework is documented and the inspection passed. | 0 |
| [Blocked](examples/blocked.json) | Pending label check, missing valid evidence, and an open exception. | 1 |
| Invalid input | Diagnostic on standard error. | 2 |

## Trace the evidence

Follow `LABEL-REVISION` in the ready manifest to the [inspection record](examples/evidence/E-INSPECT.txt). Then follow exception `EX-01` to the [rework record](examples/evidence/E-REWORK.txt). Keeping those records separate lets a reviewer check both what changed and how the correction was verified.

[passport.py](passport.py) checks scope and file hashes. A matching hash establishes consistency with the manifest. It cannot establish that the inspection took place. [sampling.py](sampling.py) documents the supported sampling plans and limits.

## Run the tests

```sh
python3 -m unittest discover -s tests -v
```

Use synthetic examples when reporting issues. Keep customer documents, production photos, and credentials out of public submissions.

## License

Licensed under the [Apache License, Version 2.0](LICENSE). Copyright 2026 IntelFactor Systems LLC; see [NOTICE](NOTICE).

The sampling plans are a demonstration, not a validated implementation of ISO 2859-1. Check them against a licensed copy of the standard before you rely on them. A `ready_for_human_review` result never approves a shipment.
