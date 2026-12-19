"""Verify and summarize evidence for a single purchase order, lot and revision."""

import argparse
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys

from sampling import check as check_sampling


IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")
DIGEST = re.compile(r"[a-f0-9]{64}")


def fields(value, names, label, optional=""):
    required, extra = set(names.split()), set(optional.split())
    if not isinstance(value, dict) or not required <= value.keys() <= required | extra:
        allowed = f"{names} (optional: {optional})" if optional else names
        raise ValueError(f"{label} must contain exactly these fields: {allowed}")


def identifier(value, label):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f"{label} must be a valid identifier")


def indexed(records, kind, names, optional=""):
    if not isinstance(records, list):
        raise ValueError(f"{kind} records must be a list")
    result = {}
    for record in records:
        fields(record, f"id {names}", kind, optional)
        identifier(record["id"], f"{kind} ID")
        key = record["id"]
        if key in result:
            raise ValueError(f"duplicate {kind} ID: {key}")
        result[key] = record
    return result


def read_regular_file(path):
    """Yield the bytes of a regular file, refusing symlinks and anything else.

    The checks run on the open file descriptor, so the file cannot be swapped for a
    symlink between the check and the read.
    """
    if path.is_symlink():
        raise ValueError("expected a regular evidence file")
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    except FileNotFoundError:
        raise ValueError("expected a regular evidence file") from None
    except OSError as exc:
        if path.is_symlink():  # O_NOFOLLOW refused a symlink swapped in after the first check
            raise ValueError("expected a regular evidence file") from None
        raise
    with os.fdopen(descriptor, "rb") as source:
        opened = os.fstat(source.fileno())
        if not stat.S_ISREG(opened.st_mode):
            raise ValueError("expected a regular evidence file")
        # Where O_NOFOLLOW does not exist (Windows), make sure the path still names the
        # file that was opened and is not a symlink.
        current = os.lstat(path)
        if stat.S_ISLNK(current.st_mode) or (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
            raise ValueError("evidence file changed while it was being read")
        yield from iter(lambda: source.read(65536), b"")


def verify_evidence(record, scope, requirements, directory):
    fields(record["scope"], "order lot revision", "evidence scope")
    if record["scope"] != scope:
        raise ValueError("order, lot or specification revision does not match")
    identifier(record["requirement"], "evidence requirement")
    if record["requirement"] not in requirements:
        raise ValueError("requirement does not exist")
    identifier(record["kind"], "evidence kind")
    timestamp = record["captured_at"]
    if not isinstance(timestamp, str) or "T" not in timestamp:
        raise ValueError("capture time must include a date and time zone")
    if datetime.fromisoformat(timestamp).utcoffset() is None:
        raise ValueError("capture time must include a time zone")
    expected = record["sha256"]
    if not isinstance(expected, str) or not DIGEST.fullmatch(expected):
        raise ValueError("declared SHA-256 is invalid")
    path = directory / f'{record["id"]}.txt'
    actual = sha256()
    for chunk in read_regular_file(path):
        actual.update(chunk)
    if actual.hexdigest() != expected:
        raise ValueError("file SHA-256 differs from the manifest")


def evaluate(manifest, directory):
    fields(manifest, "schema_version scope requirements evidence exceptions", "manifest")
    if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
        raise ValueError("unsupported manifest schema version")
    scope = manifest["scope"]
    fields(scope, "order lot revision", "scope")
    for key, value in scope.items():
        identifier(value, key)
    requirements = indexed(
        manifest["requirements"], "requirement", "kind result evidence", optional="sampling"
    )
    if not requirements:
        raise ValueError("at least one requirement is required")
    evidence = indexed(
        manifest["evidence"], "evidence", "scope requirement kind captured_at sha256"
    )
    exceptions = indexed(
        manifest["exceptions"], "exception", "requirement status disposition evidence"
    )

    verified = {}
    blockers = []
    for key, record in sorted(evidence.items()):
        try:
            verify_evidence(record, scope, requirements, directory)
        except (OSError, ValueError) as exc:
            blockers.append(f"Evidence {key}: {exc}")
        else:
            verified[key] = record

    def supports(reference, requirement, kind):
        if not isinstance(reference, str):
            return False
        record = verified.get(reference)
        return bool(record and record["requirement"] == requirement and record["kind"] == kind)

    sampling_plans = {}
    for key, requirement in sorted(requirements.items()):
        identifier(requirement["kind"], "required evidence kind")
        if requirement["result"] not in ("pass", "fail", "pending"):
            raise ValueError(f"invalid result for requirement {key}")
        if "sampling" in requirement:
            try:
                applied, problems = check_sampling(requirement["sampling"], requirement["result"])
            except ValueError as exc:
                raise ValueError(f"requirement {key}: {exc}") from None
            sampling_plans[key] = applied
            blockers.extend(f"Requirement {key}: {problem}" for problem in problems)
        if requirement["result"] != "pass":
            blockers.append(f'Requirement {key}: recorded result is {requirement["result"]}')
        if not supports(requirement["evidence"], key, requirement["kind"]):
            blockers.append(f"Requirement {key}: matching evidence is missing or invalid")

    for key, exception in sorted(exceptions.items()):
        requirement = exception["requirement"]
        identifier(requirement, "exception requirement")
        if requirement not in requirements:
            raise ValueError(f"exception {key} references an unknown requirement")
        if exception["status"] == "open":
            blockers.append(f"Exception {key}: open against requirement {requirement}")
        elif exception["status"] == "resolved":
            note = exception["disposition"]
            if not isinstance(note, str) or not note.strip():
                blockers.append(f"Exception {key}: resolution needs a disposition")
            if not supports(exception["evidence"], requirement, "corrective-action"):
                blockers.append(f"Exception {key}: corrective-action evidence is missing or invalid")
            else:
                # The requirement's passing evidence must come from after the rework, or it
                # does not show that the corrected lot passed.
                reference = requirements[requirement]["evidence"]
                recheck = verified.get(reference) if isinstance(reference, str) else None
                fixed_at = datetime.fromisoformat(verified[exception["evidence"]]["captured_at"])
                if recheck and datetime.fromisoformat(recheck["captured_at"]) <= fixed_at:
                    blockers.append(
                        f"Exception {key}: evidence for requirement {requirement} was captured "
                        "before the corrective action, so it does not show the corrected lot"
                    )
        else:
            raise ValueError(f"invalid status for exception {key}")

    return {
        "schema_version": 1,
        "scope": scope,
        "status": "blocked" if blockers else "ready_for_human_review",
        "blockers": blockers,
        "requirements": requirements,
        "sampling_plans": sampling_plans,
        "exceptions": exceptions,
        "verified_evidence": verified,
        "manifest_sha256": sha256(
            json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest(),
    }


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def exact_float(text):
    """Parse a JSON decimal, rejecting any value a float cannot hold exactly as written.

    Without this, a value such as 2.5000000000000001 would round to 2.5 and pass as a
    supported AQL.
    """
    value = float(text)
    if Decimal(text) != Decimal(repr(value)):
        raise ValueError(f"number {text} cannot be represented exactly")
    return value


def reject_constant(name):
    raise ValueError(f"{name} is not a valid JSON number")


def load_manifest(text):
    return json.loads(
        text, object_pairs_hook=unique_object, parse_float=exact_float, parse_constant=reject_constant
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("evidence_directory", type=Path)
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest.read_text(encoding="utf-8"))
        report = evaluate(manifest, args.evidence_directory)
    except (OSError, ValueError) as exc:
        print(f"Invalid input: {exc}", file=sys.stderr)
        return 2
    except RecursionError:
        print("Invalid input: manifest is nested too deeply", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["blockers"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
